// 後端 API 用戶端。所有 /api/* 請求由 Next.js 的 route handler 轉發到後端。

export type Role = "admin" | "engineer" | "viewer";
export type DocType = "model_3d" | "drawing_2d" | "standard" | "form" | "catalog" | "calculation" | "other";
export type DocState = "in_work" | "in_review" | "released" | "obsolete";

export interface UserBrief {
  id: number;
  username: string;
  display_name: string;
}
export interface User extends UserBrief {
  email: string;
  role: Role;
  is_active: boolean;
  /** local＝PDM 本機密碼；ldap＝AD 帳號 */
  auth_source: "local" | "ldap";
  synced_at: string | null;
  department: string;
  pending_approval: boolean;
  must_change_password: boolean;
  reset_requested_at: string | null;
  created_at: string | null;
  /** P104：職務（有設定模組權限的群組）名稱 */
  jobs: string[];
  needs_job: boolean;
  /** 只有 /api/auth/me 會帶：模組 → 等級，沒列到的是不可看 */
  permissions?: Partial<Record<ModuleKey, PermLevel>>;
  /** P105：是專案負責人 */
  leads_projects?: boolean;
}
export type PermLevel = "view" | "edit" | "manage";
export type ModuleKey =
  | "projects" | "documents" | "design" | "release" | "change" | "inquiry" | "cost" | "quality" | "production" | "service" | "parts"
  | "sales" | "timesheet" | "reports" | "ai";
export interface PermissionModules {
  modules: { key: ModuleKey; label: string; description: string }[];
  levels: { key: PermLevel | "none"; label: string }[];
  templates: { key: string; name: string; description: string; permissions: Partial<Record<ModuleKey, PermLevel>> }[];
}
/** P108：暫停與結案的不提醒、不列入主管總覽 */
export type ProjectStatus = "active" | "paused" | "closed";
export interface Project {
  id: number;
  code: string;
  name: string;
  description: string;
  workflow_template_id: number | null;
  /** P105 專案負責人：可以派自己專案的工作 */
  owner_id: number | null;
  owner_name: string | null;
  status: ProjectStatus;
}
export interface Category {
  id: number;
  name: string;
  parent_id: number | null;
}
export interface Version {
  id: number;
  label: string;
  full_number: string;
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
  ecn: { id: number; number: string } | null;
  created_by: UserBrief;
  created_at: string;
  renditions: RenditionKind[];
  cad: CadVersionStatus | null;
  /** 檔案內容（P12）；空字串 = 尚未處理 */
  content_status: ContentStatus;
  content_pages: number;
  ocr_pages: number;
  /** 浮水印狀態（P13），文字見 /api/watermark/status 的 labels */
  watermark_state: WatermarkState;
  titleblock: TitleblockSummary | null;
  approval: ApprovalSnapshot | null;
  qr_token: string | null;
}

// ---------------------------------------------------------------- 浮水印（P13）

export type WatermarkState = "released" | "unreleased" | "superseded" | "obsolete";
export interface WatermarkStatus {
  enabled: boolean;
  apply: { preview: boolean; download: boolean; pack: boolean };
  labels: Record<WatermarkState, string>;
  can_download_original: boolean;
}
export const WATERMARK_COLORS: Record<WatermarkState, string> = {
  released: "green",
  unreleased: "gold",
  superseded: "orange",
  obsolete: "red",
};

// ---------------------------------------------------------------- 檔案內容與掃描文字辨識（P12）

export type ContentStatus = "" | "text" | "ocr" | "partial" | "no_text" | "failed" | "unsupported";
export const CONTENT_STATUS: Record<string, { label: string; color: string }> = {
  "": { label: "內容處理中", color: "default" },
  pending: { label: "未處理", color: "default" },
  text: { label: "文字層", color: "green" },
  ocr: { label: "OCR", color: "blue" },
  partial: { label: "部分辨識", color: "gold" },
  no_text: { label: "無文字", color: "default" },
  failed: { label: "辨識失敗", color: "red" },
  unsupported: { label: "不抽內容", color: "default" },
};
export function contentText(v: Pick<Version, "content_status" | "content_pages" | "ocr_pages">) {
  const s = CONTENT_STATUS[v.content_status] ?? CONTENT_STATUS[""];
  if (v.content_status === "ocr" || v.content_status === "partial") return `${s.label} ${v.ocr_pages} 頁`;
  if (v.content_status === "text") return `${s.label} ${v.content_pages || 1} 頁`;
  return s.label;
}

// ---------------------------------------------------------------- CAD Worker（P6）

export type RenditionKind = "pdf" | "step" | "stl" | "png";
export type CadJobStatus = "pending" | "running" | "done" | "failed";
export interface CadVersionStatus {
  job_id: number;
  status: CadJobStatus;
  kind: string;
  error: string;
  attempts: number;
  finished_at: string | null;
  notes: string[];
}
export const CAD_STATUS: Record<CadJobStatus, { label: string; color: string }> = {
  pending: { label: "等待轉檔", color: "default" },
  running: { label: "轉檔中", color: "processing" },
  done: { label: "已轉檔", color: "success" },
  failed: { label: "轉檔失敗", color: "error" },
};
export const CAD_KINDS: Record<string, string> = {
  sw_part: "SolidWorks 零件",
  sw_assembly: "SolidWorks 組立",
  sw_drawing: "SolidWorks 工程圖",
  dwg: "AutoCAD 圖面",
};
export interface CadJobBrief {
  id: number;
  document_id: number;
  number: string;
  title: string;
  filename: string;
  kind: string;
  status: CadJobStatus;
  attempts: number;
  worker_name: string;
  error: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}
export interface CadWorkerInfo {
  name: string;
  version?: string;
  kinds?: string[];
  last_seen: string;
}
export interface CadStatus {
  counts: Record<CadJobStatus, number>;
  workers: CadWorkerInfo[];
  failed: CadJobBrief[];
  running: CadJobBrief[];
}
export interface CadSettings {
  property_map: { property: string; field: string }[];
  auto_apply_empty: boolean;
  bom_policy: "overwrite" | "if_empty";
}

/** CAD Worker 轉出的衍生檔網址 */
export function renditionUrl(docId: number, versionId: number, kind: RenditionKind, download = false) {
  return authUrl(`/api/documents/${docId}/versions/${versionId}/rendition/${kind}${download ? "?download=true" : ""}`);
}
export interface Doc {
  id: number;
  /** 完整編號；圖面與 3D 含版次（RSH320AB0003） */
  doc_number: string;
  /** 編號主體（RSH320AB00） */
  base_number: string;
  revision: string;
  revision_in_number: boolean;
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
  active_review: ReviewBrief | null;
  /** 搜尋檔案內容時：最新版本第一個符合的頁與片段 */
  content_hit?: { page: number; snippet: string } | null;
  /** 未結的現場回報（P26，只有單筆查詢會算） */
  open_field_reports?: number;
  /** 定期複審（P27，只有規範、表單、型錄） */
  periodic_review?: PeriodicReviewInfo | null;
  /** 待回收的舊版紙本（P31，只有單筆查詢） */
  paper_recall_count?: number;
}
export interface AuditEntry {
  id: number;
  action: string;
  entity_type?: string;
  entity_id?: number | null;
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
  calculation: "計算書",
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
  login: "登入",
  login_failed: "登入失敗",
  login_denied: "登入被拒（AD 無 PDM 權限）",
  ldap_sync: "AD 同步",
  use_ldap: "改用 AD 登入",
  signup: "申請帳號",
  approve_signup: "核准帳號申請",
  reject_signup: "拒絕帳號申請",
  password_reset_request: "申請重設密碼",
  reset_password: "重設密碼（臨時密碼）",
  change_password: "修改密碼",
  backup: "備份",
  test_email: "寄測試信",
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
  direct_release: "直接發行",
  import_release: "匯入發行",
  import_revision: "匯入版次",
  revise: "開新版次",
  obsolete: "作廢",
  attach: "掛上文件",
  detach: "移除文件",
  submit: "送審",
  submit_review: "送審",
  approve: "核准",
  reject: "不同意並結案",
  return_step: "退回到前面關卡",
  return_submitter: "退回送審人修改",
  resubmit: "重新送出",
  review_returned: "審核退回修改",
  cancel: "撤回",
  review_rejected: "審核退回",
  review_cancelled: "審核撤回",
  review_approved: "審核通過",
  execute: "執行",
  close: "結案",
  delete: "刪除",
  bom_update: "修改 BOM",
  bom_export: "匯出 BOM",
  pack: "打包下載",
  api_key_create: "建立 API 金鑰",
  api_key_revoke: "停用 API 金鑰",
  ai_ask: "AI 問答",
  ai_extract: "AI 擷取資料",
  ai_accept: "套用 AI 建議",
  ai_reject: "忽略 AI 建議",
  ai_settings: "修改 AI 設定",
  content_index: "建立檔案內容索引",
  content_redo: "重新辨識檔案內容",
  download_original: "下載原檔（無浮水印）",
  watermark_settings: "修改浮水印設定",
  report_export: "匯出報表",
  visual_compare: "圖面版本比對",
  deliverable_create: "新增交付項目",
  deliverable_update: "修改交付項目",
  deliverable_delete: "刪除交付項目",
  deliverable_import: "匯入交付清單",
  deliverable_reminders: "執行每日提醒",
  transmittal_create: "建立發圖單",
  transmittal_delete: "刪除發圖單草稿",
  transmittal_issue: "發出發圖單",
  transmittal_reissue: "依 ECN 重發",
  titleblock_recheck: "重新檢查標題欄",
  titleblock_ignore: "忽略標題欄不一致",
  titleblock_settings: "修改標題欄檢查設定",
  titleblock_check_all: "檢查全部圖面標題欄",
  approval_stamp_settings: "修改核准章設定",
  qr_scan: "掃描圖面 QR 碼",
  field_report_create: "現場回報",
  field_report_acknowledge: "認領現場回報",
  field_report_reply: "回覆現場回報",
  field_report_resolve: "現場回報結案",
  field_report_reopen: "重新開啟現場回報",
  field_report_convert: "現場回報轉 ECR",
  field_report_settings: "修改現場回報設定",
  periodic_review_confirm: "定期複審：確認仍有效",
  periodic_review_revise: "定期複審：需改版",
  periodic_review_update: "修改複審負責人或週期",
  periodic_review_settings: "修改定期複審設定",
  transmittal_reply: "登記發圖回覆",
  transmittal_cancel: "作廢發圖單",
  milestone_create: "新增專案階段",
  milestone_update: "修改專案階段",
  milestone_delete: "刪除專案階段",
  item_create: "建立料號",
  item_update: "修改料號",
  item_activate: "啟用料號",
  item_inactivate: "停用料號",
  item_import: "匯入料號",
  item_backfill: "從已發行圖面補建料號",
  erp_resend: "重送 ERP 料號事件",
  markup_create: "新增審查標註",
  markup_update: "修改審查標註",
  markup_delete: "刪除審查標註",
  markup_reply: "回覆審查標註",
  markup_export: "匯出審查意見",
  markup_settings: "修改審查意見設定",
  number_rule_create: "建立圖號規則",
  number_rule_update: "修改圖號規則",
  number_reserve: "申請圖號",
  number_void: "作廢圖號",
  number_extend: "延長圖號預約",
  number_reassign: "轉移圖號預約",
  number_release: "釋出圖號",
  number_settings: "修改圖號申請設定",
  transmittal_download: "下載發圖檔案包",
  portal_link: "產生／延長廠商連結",
  portal_send: "寄送廠商連結",
  portal_revoke: "收回廠商連結",
  portal_view: "廠商開啟連結",
  portal_download: "廠商下載檔案",
  portal_ack: "廠商簽收",
  portal_reply: "廠商線上回覆",
  portal_settings: "修改廠商入口設定",
  submittal_create: "建立廠商送審",
  submittal_update: "修改廠商送審",
  submittal_cancel: "作廢廠商送審",
  submittal_reviewers: "設定送審會簽",
  submittal_link: "產生／延長送審連結",
  submittal_send: "寄送送審連結",
  submittal_revoke: "收回送審連結",
  submittal_comment: "送審內部意見",
  submittal_decide: "送審審查結果",
  submittal_settings: "修改廠商送審設定",
  submittal_portal_view: "廠商開啟送審連結",
  submittal_portal_submit: "廠商送審上傳",
  submittal_portal_download: "廠商下載送審檔案",
  paper_create: "登記紙本圖",
  paper_update: "修改紙本登記",
  paper_cancel: "作廢紙本登記",
  paper_mark: "登記紙本回收結果",
  paper_recall: "舊版紙本改為待回收",
  paper_from_transmittal: "發圖單自動登記紙本",
  paper_lend: "借出紙本正本",
  paper_return: "歸還紙本正本",
  paper_extend: "延長紙本借期",
  paper_settings: "修改紙本圖設定",
  lesson_create: "新增設計經驗",
  material_create: "新增材料",
  material_update: "修改材料",
  material_delete: "刪除材料",
  process_option_create: "新增熱處理／表面處理",
  process_option_update: "修改熱處理／表面處理",
  process_option_delete: "刪除熱處理／表面處理",
  lesson_update: "修改設計經驗",
  lesson_archive: "封存設計經驗",
  lesson_restore: "恢復設計經驗",
  lesson_settings: "修改設計經驗設定",
  calc_sheet_save: "修改計算資料",
  calc_link_add: "新增計算書關聯",
  calc_link_remove: "刪除計算書關聯",
  calc_confirm: "確認計算書仍適用",
  calc_settings: "修改計算書設定",
  bom_compare_export: "匯出 BOM 比較",
  dr_create: "新增設計審查會議",
  dr_update: "修改設計審查會議",
  dr_status: "變更設計審查狀態",
  dr_delete: "刪除設計審查會議",
  dr_action_create: "新增審查待辦",
  dr_action_update: "修改審查待辦",
  dr_action_close: "審查待辦結案",
  dr_action_reopen: "重新開啟審查待辦",
  dr_settings: "修改設計審查設定",
  qc_create: "新增檢驗單",
  qc_update: "修改檢驗單",
  qc_delete: "刪除檢驗單",
  qc_complete: "完成檢驗",
  qc_reopen: "重新開啟檢驗單",
  qc_ecr: "檢驗單轉 ECR",
  ts_create: "新增公差分析",
  ts_update: "修改公差分析",
  ts_delete: "刪除公差分析",
  ts_confirm: "確認公差分析",
  ts_reopen: "重新開啟公差分析",
  ts_copy: "複製公差分析",
  fmea_create: "新增 DFMEA",
  fmea_update: "修改 DFMEA",
  fmea_confirm: "確認 DFMEA",
  fmea_reopen: "重新開啟 DFMEA",
  fmea_action: "更新 DFMEA 對策",
  fmea_delete: "刪除 DFMEA",
  reuse_preference: "設定優選／限用",
  reuse_merge: "合併重複料號",
  reuse_dismiss: "標記不是重複",
  reuse_undo: "復原重複料號處理",
  reuse_settings: "修改共用件設定",
  fmea_copy: "複製 DFMEA",
  fmea_settings: "修改 DFMEA 設定",
  requirement_create: "新增需求",
  requirement_update: "修改需求",
  requirement_revise: "修訂需求（加版次）",
  requirement_approve: "核定需求",
  requirement_cancel: "取消需求",
  requirement_reopen: "重新開啟需求",
  requirement_delete: "刪除需求",
  requirement_link: "新增需求關聯",
  requirement_unlink: "移除需求關聯",
  requirement_confirm: "確認需求關聯",
  requirement_import: "匯入需求",
  requirement_settings: "修改需求追溯設定",
  timesheet_create: "新增工時",
  timesheet_update: "修改工時",
  timesheet_delete: "刪除工時",
  timesheet_settings: "修改工時設定",
  timesheet_rate: "修改時薪",
  project_budget: "修改專案預算工時",
  ecn_effectivity: "設定 ECN 生效點",
  ecn_effective: "ECN 已生效",
  ecn_disposition_create: "新增 ECN 舊版處置",
  ecn_disposition_update: "修改 ECN 舊版處置",
  ecn_disposition_delete: "刪除 ECN 舊版處置",
  ecn_disposition_done: "完成 ECN 舊版處置",
  ecn_disposition_undone: "取消完成 ECN 舊版處置",
  ecn_effectivity_settings: "修改 ECN 生效設定",
  machine_create: "新增機台",
  machine_update: "修改機台",
  machine_delete: "刪除機台",
  machine_freeze: "凍結機台組態",
  machine_retrofit: "更新機台改裝",
  machine_import: "匯入機台",
  machine_settings: "修改機台提醒設定",
  field_report_machine: "指定現場回報的機台",
  part_lifecycle: "修改外購件生命週期",
  part_alternate: "修改替代料",
  part_eol_settings: "修改停產提醒設定",
  eol_case_create: "開停產處理案",
  eol_case_update: "修改停產處理案",
  eol_case_close: "停產處理案結案",
  eol_case_reopen: "重開停產處理案",
  eol_case_ecn: "停產處理案連結 ECN",
  spare_def_create: "新增機種備品",
  spare_def_update: "修改機種備品",
  spare_def_delete: "刪除機種備品",
  spare_quote_create: "建立備品報價單",
  spare_quote_update: "修改備品報價單",
  spare_quote_status: "變更備品報價單狀態",
  option_group_create: "新增選配群組",
  option_group_update: "修改選配群組",
  option_group_delete: "刪除選配群組",
  option_value_create: "新增選項",
  option_value_update: "修改選項",
  option_value_delete: "刪除選項",
  option_rule_create: "新增選配規則",
  option_rule_delete: "刪除選配規則",
  machine_options: "修改機台配置",
  item_family_create: "新增零件族",
  item_family_update: "修改零件族",
  item_family_delete: "刪除零件族",
  item_params: "修改料號參數",
  item_params_bulk: "批次套用零件族",
  drawing_rule_create: "新增標註規則",
  drawing_rule_update: "修改標註規則",
  drawing_rule_delete: "刪除標註規則",
  drawing_std_settings: "修改標註檢查設定",
  annotation_waive: "放行標註檢查",
  annotation_recheck: "重新檢查圖面標註",
  prototype_build_create: "建立試作",
  prototype_build_update: "修改試作",
  prototype_build_delete: "刪除試作",
  prototype_build_freeze: "重新凍結試作 BOM",
  prototype_issue_create: "新增試作問題",
  prototype_issue_update: "修改試作問題",
  prototype_issue_status: "變更試作問題狀態",
  prototype_issue_verify: "驗證試作問題",
  prototype_issue_ecr: "試作問題轉 ECR",
  prototype_issue_photo: "試作問題照片",
  work_center_create: "新增工作中心",
  work_center_update: "修改工作中心",
  work_center_delete: "刪除工作中心",
  item_operation_update: "修改加工途程",
  exchange_rate_update: "修改匯率",
  exchange_rate_delete: "刪除匯率",
  cost_estimate_create: "建立成本估算單",
  cost_estimate_update: "修改成本估算單",
  cost_estimate_recalc: "重新計算估算單",
  cost_estimate_approve: "核定估算單",
  cost_estimate_void: "作廢估算單",
  cost_estimate_copy: "複製估算單",
  cost_estimate_delete: "刪除估算單",
  dfm_settings: "修改 DFM 送審設定",
  dfm_rule_create: "新增 DFM 規則",
  dfm_rule_update: "修改 DFM 規則",
  dfm_rule_delete: "刪除 DFM 規則",
  dfm_review_start: "開始 DFM 檢查",
  dfm_review_update: "填寫 DFM 檢查",
  dfm_review_recheck: "重新檢查 DFM",
  dfm_review_complete: "完成 DFM 檢查",
  dfm_review_reopen: "重新開啟 DFM 檢查",
  dfm_review_delete: "刪除 DFM 檢查",
  mech_calc_create: "新增機構計算",
  mech_calc_update: "修改機構計算",
  mech_calc_delete: "刪除機構計算",
  mech_calc_to_calc: "機構計算寫入計算書",
  mech_calc_settings: "修改機構計算設定",
  dfa_create: "建立 DFA 分析",
  dfa_copy: "複製 DFA 分析",
  dfa_update: "填寫 DFA 分析",
  dfa_complete: "完成 DFA 分析",
  dfa_reopen: "重新開啟 DFA 分析",
  dfa_delete: "刪除 DFA 分析",
  geometry_backfill: "補算 3D 外形特徵",
  sc_start: "開始自檢",
  sc_save: "儲存自檢",
  sc_sync: "更新自檢項目",
  sc_complete: "完成自檢",
  sc_reopen: "重新開啟自檢",
  sc_review: "審核自檢項目",
  checklist_create: "新增送審檢查表",
  checklist_update: "修改送審檢查表",
  checklist_delete: "刪除送審檢查表",
  transmittal_export: "匯出發圖登記表",
  recipient_create: "新增收件單位",
  recipient_update: "修改收件單位",
  cad_convert: "CAD 轉檔",
  cad_retry: "重新轉檔",
  cad_requeue: "回補 CAD 轉檔",
  cad_settings: "修改 CAD Worker 設定",
  assign_job: "指派職務",
  project_status: "變更專案狀態",
  task_create: "新增工作",
  task_update: "修改工作",
  task_delete: "刪除工作",
  task_completed: "完成工作",
  sales_request_create: "需求單：建立",
  sales_request_update: "需求單：修改",
  sales_request_supply: "需求單：補充",
  sales_request_comment: "需求單：說明",
  sales_request_dispatch: "需求單：派工",
  sales_request_need_info: "需求單：請業務補充",
  sales_request_date: "需求單：完成日改變",
  sales_request_done: "需求單：設計部完成",
  sales_request_reopen: "需求單：重新處理",
  sales_request_confirm: "需求單：業務確認",
  sales_request_reject: "需求單：業務退回",
  sales_request_auto_close: "需求單：自動結案",
  sales_request_cancel: "需求單：取消",
  sales_request_file_add: "需求單：加附件",
  sales_request_file_delete: "需求單：刪除附件",
  line_bind: "LINE：綁定",
  line_unbind: "LINE：解除綁定",
  line_settings: "LINE：修改設定",
  line_check: "LINE：連線檢查",
  line_webhook: "LINE：設定 Webhook",
  line_menu: "LINE：建立選單",
  line_test: "LINE：測試發送",
  sales_order_create: "訂單：登錄",
  sales_order_revise: "訂單：改單",
  sales_order_link: "訂單：連結專案或詢價",
  sales_order_check_ok: "訂單：業務核對無誤",
  sales_order_check_wrong: "訂單：業務回報要修改",
  sales_order_stage: "訂單：回報進度",
  sales_order_stage_done: "訂單：階段完成",
  sales_order_replan: "訂單：重算預定日",
  sales_order_project: "訂單：建立專案",
  sales_order_machines: "訂單：機台",
  sales_order_part_shipped: "訂單：部分出貨",
  sales_order_shipped: "訂單：全部出貨",
  sales_order_unship: "訂單：取消出貨",
  sales_order_risk: "訂單：可能延誤",
  sales_order_late: "訂單：超過交期",
  sales_order_recovered: "訂單：回到正常",
  sales_order_cancel: "訂單：取消",
  sales_order_restore: "訂單：恢復",
  sales_order_delete: "訂單：刪除",
  sales_order_export: "訂單：匯出",
  sales_order_file_add: "訂單：加附件",
  sales_order_file_delete: "訂單：刪除附件",
  sales_settings: "修改需求單設定",
  inquiry_won: "登錄藍單，詢價標為接單",
  customer_owner: "指定客戶負責業務",
  task_rework: "業務退回工作",
  task_cancel: "取消工作",
  task_file_add: "上傳工作附件",
  task_file_delete: "刪除工作附件",
  overtime_save: "登記加班",
  leave_add: "新增請假",
  leave_remove: "刪除請假",
  calendar_set: "設定工作行事曆",
  calendar_import: "匯入假日",
  weekly_report_generate: "產生週報",
  weekly_report_finalize: "週報定稿",
  weekly_report_settings: "修改週報設定",
  legacy_upload: "上傳舊系統備份",
  legacy_import_start: "開始匯入舊系統",
  legacy_import_resume: "繼續匯入舊系統",
  legacy_import: "匯入舊系統資料",
  legacy_import_purge: "清除試匯",
  legacy_import_delete: "刪除舊系統讀取結果",
  legacy_backup_delete: "刪除舊系統備份檔",
  legacy_choices_export: "匯出舊系統整理結果",
  legacy_choices_import: "套用舊系統整理結果",
  // 週報、加班與工作
  weekly_report_note: "填寫週報說明",
  weekly_report_regenerate: "重新產生週報",
  weekly_report_delete: "刪除週報",
  overtime_approve: "核准加班",
  overtime_reject: "退回加班",
  overtime_cancel: "取消加班",
  task_start: "開始工作",
  task_done: "回報工作完成",
  task_reopen: "重新開啟工作",
  task_block: "回報工作卡住",
  task_unblock: "解除工作卡住",
  task_restore: "恢復已取消的工作",
  task_link: "連結工作圖面",
  task_link_update: "修改工作圖面連結",
  task_unlink: "移除工作圖面連結",
  task_deliverables: "指定工作的交付項目",
  task_template_save: "儲存工作範本",
  task_template_delete: "刪除工作範本",
  // 客戶詢價
  inquiry_create: "新增客戶詢價",
  inquiry_update: "修改客戶詢價",
  inquiry_delete: "刪除客戶詢價",
  inquiry_submit: "詢價送評估",
  inquiry_evaluate: "填寫詢價評估",
  inquiry_reply: "回覆詢價",
  inquiry_reopen: "重新開啟詢價",
  inquiry_lost: "詢價標為未成交",
  inquiry_cancel: "取消詢價",
  inquiry_convert: "詢價轉專案",
  inquiry_settings: "修改詢價設定",
  inquiry_ai_eval: "AI 評估詢價",
  inquiry_ai_apply: "套用 AI 詢價評估",
  inquiry_ai_dismiss: "不採用 AI 詢價評估",
  // 設計知識搜尋與 AI 助理
  knowledge_ask: "設計知識 AI 問答",
  knowledge_save: "收藏設計知識搜尋",
  knowledge_unsave: "取消收藏設計知識搜尋",
  knowledge_synonym_create: "新增同義詞",
  knowledge_synonym_update: "修改同義詞",
  knowledge_synonym_delete: "刪除同義詞",
  knowledge_synonym_glossary: "從對照詞庫帶入同義詞",
  knowledge_synonym_import: "匯入同義詞",
  ai_slides: "AI 回答做成簡報",
  // 凸輪案例
  cam_case_create: "新增凸輪案例",
  cam_case_update: "修改凸輪案例",
  cam_case_delete: "刪除凸輪案例",
  cam_case_import: "匯入凸輪案例",
  cam_case_ai_review: "AI 彙整凸輪案例經驗",
  cam_case_ai_apply: "套用 AI 凸輪案例經驗",
  cam_case_ai_dismiss: "不採用 AI 凸輪案例經驗",
  // 機構計算、計算包、公差分析
  common_fit_create: "新增常用配合",
  common_fit_update: "修改常用配合",
  common_fit_delete: "刪除常用配合",
  mech_calc_use_part: "機構計算選用外購件",
  calc_pack_create: "新增計算包",
  calc_pack_update: "修改計算包",
  calc_pack_delete: "刪除計算包",
  calc_pack_axis: "計算包新增軸",
  calc_pack_axis_delete: "計算包刪除軸",
  calc_pack_add_run: "計算包加入計算紀錄",
  calc_pack_remove_run: "計算包移除計算紀錄",
  calc_pack_release: "發行計算包規格表",
  calc_pack_to_calc: "計算包寫入計算書",
  ts_simulate: "執行公差分析模擬",
  ts_to_calc: "公差分析寫入計算書",
  // 設計審查、設計階段閘門、ECR
  dr_ai_review: "AI 審查草稿（設計審查／閘門）",
  dr_ai_apply: "套用 AI 審查草稿",
  dr_ai_dismiss: "不採用 AI 審查草稿",
  dr_ai_asked: "標記 AI 建議提問",
  gate_settings: "修改閘門設定",
  gate_template_create: "新增閘門範本",
  gate_template_update: "修改閘門範本",
  gate_template_delete: "刪除閘門範本",
  gate_project_settings: "修改專案閘門設定",
  gate_manual: "更新閘門人工項目",
  gate_request: "閘門送簽核",
  gate_decide: "閘門簽核結果",
  gate_condition: "更新閘門附帶條件",
  gate_reopen: "重開閘門",
  gate_waive: "豁免閘門",
  ecr_ai_review: "AI 影響分析",
  ecr_ai_apply: "套用 AI 影響分析",
  ecr_ai_dismiss: "不採用 AI 影響分析",
  ecr_checklist: "修改 ECR 檢查清單",
  ecr_checklist_done: "完成 ECR 檢查項目",
  ecr_checklist_undo: "取消完成 ECR 檢查項目",
  // 管制計畫、量具、SPC
  cp_create: "新增管制計畫",
  cp_update: "修改管制計畫",
  cp_release: "發行管制計畫",
  cp_revise: "管制計畫改版",
  cp_delete_draft: "刪除管制計畫草稿",
  cp_obsolete: "作廢管制計畫",
  cp_confirm_keep: "確認沿用管制計畫",
  gauge_create: "新增量具",
  gauge_update: "修改量具",
  gauge_status: "變更量具狀態",
  gauge_send: "量具送校",
  gauge_calibrate: "登錄量具校正",
  gauge_check: "登錄量具點檢",
  gauge_review: "確認治具（圖面改版）",
  gauge_override: "特准使用無效量具",
  gauge_borrow: "借出量具",
  gauge_return: "歸還量具",
  gauge_import: "匯入量具清冊",
  gauge_settings: "修改量具設定",
  spc_create: "新增 SPC 管制項目",
  spc_update: "修改 SPC 管制項目",
  spc_status: "變更 SPC 管制項目狀態",
  spc_delete: "刪除 SPC 管制項目",
  spc_freeze: "凍結 SPC 管制界限",
  spc_recalc: "SPC 管制界限改回自動計算",
  spc_exclude: "排除 SPC 量測點",
  spc_include: "取消排除 SPC 量測點",
  spc_point_add: "新增 SPC 量測點",
  spc_point_delete: "刪除 SPC 量測點",
  spc_import: "匯入 SPC 量測點",
  spc_alarm_ack: "確認 SPC 異常",
  spc_alarm_close: "SPC 異常結案",
  spc_settings: "修改 SPC 設定",
  // 出貨精度檢驗、分度補償
  precision_template_save: "修改機種精度檢驗範本",
  precision_create: "新增精度檢驗",
  precision_complete: "完成精度檢驗",
  precision_approve: "核准精度檢驗",
  precision_reopen: "重新開啟精度檢驗",
  precision_cancel: "作廢精度檢驗",
  index_comp_create: "建立分度補償工作",
  index_comp_write: "寫入分度補償參數",
  index_comp_cancel: "作廢分度補償工作",
  // 品質異常與 8D
  quality_create: "新增品質異常",
  quality_update: "修改品質異常",
  quality_advance: "品質異常進入下一階段",
  quality_submit: "品質異常送核准結案",
  quality_approve: "核准品質異常結案",
  quality_send_back: "退回品質異常結案",
  quality_close: "品質異常直接結案（輕微）",
  quality_cancel: "作廢品質異常",
  quality_reopen: "重新開啟品質異常",
  quality_cost: "登記品質損失成本",
  quality_ecr: "品質異常轉 ECR",
  quality_vendor_request: "請廠商回覆 8D",
  quality_vendor_reply: "廠商回覆 8D",
  quality_vendor_accept: "接受廠商 8D 回覆",
  quality_vendor_reject: "退回廠商 8D 回覆",
  quality_settings: "修改品質異常設定",
  // 作業指導書、組裝紀錄
  wi_create: "新增作業指導書",
  wi_update: "修改作業指導書",
  wi_release: "發行作業指導書",
  wi_revise: "作業指導書改版",
  wi_delete_draft: "刪除作業指導書草稿",
  wi_obsolete: "作廢作業指導書",
  wi_ai_draft: "AI 草擬作業指導書",
  wi_ai_apply: "套用 AI 作業指導書草稿",
  assembly_start: "開始組裝紀錄",
  assembly_entry: "填寫組裝檢查項",
  assembly_photo: "上傳組裝照片",
  assembly_step_done: "完成組裝步驟",
  assembly_complete: "完成組裝紀錄",
  assembly_reopen: "重新開啟組裝紀錄",
  assembly_delete: "刪除組裝紀錄",
  assembly_ship_warning: "出貨檢查有缺項",
  assembly_settings: "修改組裝紀錄設定",
  // 預壓、夾緊、潤滑
  preload_spec_save: "修改機種預壓規格",
  preload_create: "新增預壓調整紀錄",
  preload_round: "登記預壓調整回合",
  preload_accept: "接受預壓調整紀錄",
  preload_reopen: "重新開啟預壓調整紀錄",
  preload_cancel: "作廢預壓調整紀錄",
  clamp_spec_save: "修改機種夾緊器規格",
  clamp_test_create: "新增夾緊測試",
  clamp_test_item: "填寫夾緊測試量測",
  clamp_test_accept: "接受夾緊測試",
  clamp_test_reopen: "重新開啟夾緊測試",
  clamp_test_cancel: "作廢夾緊測試",
  lube_oil_save: "儲存油品",
  lube_spec_save: "修改機種潤滑點",
  lube_record_create: "新增潤滑紀錄",
  lube_record_item: "填寫潤滑紀錄",
  lube_record_accept: "接受潤滑紀錄",
  lube_record_reopen: "重新開啟潤滑紀錄",
  lube_record_cancel: "作廢潤滑紀錄",
  lube_maintenance_order: "開立換油保養工單",
  // 現場看圖、控制器參數、出貨文件包
  shop_view: "現場看圖",
  shop_settings: "修改現場看圖設定",
  param_template_create: "新增控制器參數範本",
  param_template_update: "修改控制器參數範本",
  param_template_delete: "刪除控制器參數範本",
  machine_params_save: "儲存機台參數新版本",
  machine_params_download: "下載機台參數",
  machine_params_settings: "修改機台參數設定",
  ship_doc_defs: "修改隨機文件清單",
  ship_package_create: "建立出貨文件包",
  ship_package_approve: "核准出貨文件包",
  ship_package_cancel: "作廢出貨文件包",
  ship_package_link: "產生出貨文件包客戶連結",
  ship_package_unlink: "停用出貨文件包客戶連結",
  ship_docs_settings: "修改出貨文件包設定",
  // 服務工單與保固
  service_create: "新增服務工單",
  service_update: "修改服務工單",
  service_start: "開始處理服務工單",
  service_part_add: "服務工單加入更換零件",
  service_photo: "上傳服務工單照片",
  service_sign: "服務工單客戶簽名",
  service_complete: "完成服務工單",
  service_reopen: "重新開啟服務工單",
  service_cancel: "作廢服務工單",
  service_settings: "修改服務與保固設定",
  machine_warranty: "修改機台保固",
  warranty_policy: "修改機種保固規則",
  // 標準件
  std_builtin: "載入內建標準件範本",
  std_cleanup: "標準件規格清理",
  std_parts_settings: "修改標準件設定",
  // 多語對照與翻譯
  "glossary.create": "新增對照詞",
  "glossary.update": "修改對照詞",
  "glossary.delete": "刪除對照詞",
  "glossary.confirm": "確認對照詞譯名",
  "glossary.import": "匯入對照詞庫",
  "translation.save": "批次儲存多語品名",
  "translation.confirm": "確認多語品名",
  "translation.update": "修改多語品名",
  "translation.import": "匯入多語品名",
  // 新人訓練
  training_path_create: "新增學習路徑",
  training_path_update: "修改學習路徑",
  training_path_delete: "刪除學習路徑",
  training_ai_quiz: "AI 草擬測驗題目",
  training_ai_apply: "套用 AI 測驗題目",
  training_ai_dismiss: "不採用 AI 測驗題目",
  training_enroll: "指派學習路徑",
  training_enroll_update: "修改學習路徑指派",
  training_item_done: "更新訓練項目進度",
  training_task_confirm: "確認或退回實作任務",
  training_quiz: "新人訓練測驗",
  training_stage_sign: "新人訓練階段簽核",
  training_final_sign: "新人訓練結訓",
  training_settings: "修改新人訓練設定",
  // 意見回報、說明文章
  feedback_create: "新增意見回報",
  feedback_update: "修改意見回報",
  feedback_comment: "意見回報留言",
  help_article_create: "新增說明文章",
  help_article_update: "修改說明文章",
  help_article_delete: "刪除說明文章",
  help_defaults: "載入內建說明文章",
  manual_download: "下載說明書",
  // 帳號權限檢查、上線驗收、全面上線、例行維護
  access_review_record: "登記帳號權限檢查結果",
  user_handover: "離職交接",
  go_live_defaults: "載入上線驗收項目",
  go_live_item_create: "新增上線驗收項目",
  go_live_item_update: "修改上線驗收項目",
  go_live_item_delete: "刪除上線驗收項目",
  go_live_result: "登記上線驗收結果",
  go_live_auto_results: "自動寫入上線驗收結果",
  rollout_cutover: "設定切換日",
  rollout_announce: "發送上線公告",
  rollout_nas_scan: "掃描 NAS 新檔",
  rollout_signoff_create: "發起上線簽核",
  rollout_sign: "上線簽核",
  rollout_signoff_cancel: "取消上線簽核單",
  maintenance_defaults: "載入例行維護項目",
  maintenance_task_update: "新增／修改例行維護項目",
  maintenance_run: "登記例行維護結果",
  maintenance_go_live: "例行維護寫入上線驗收",
  // 舊圖匯入、系統更新
  import_plan_create: "新增舊圖匯入計畫",
  import_plan_update: "修改舊圖匯入計畫",
  import_plan_delete: "刪除舊圖匯入計畫",
  import_batch_create: "建立舊圖匯入批次",
  import_batch_delete: "刪除舊圖匯入批次",
  import_batch_start: "開始舊圖匯入",
  import_batch_done: "舊圖匯入結束",
  import_spot_sample: "舊圖匯入隨機抽查",
  import_spot_check: "登記舊圖抽查結果",
  system_update_validated: "驗證系統更新包",
  system_update_start: "開始系統更新",
  system_update_cancel: "取消系統更新",
  system_update_finished: "系統更新結束",
};

export const ENTITY_TYPES: Record<string, string> = {
  ai: "AI",
  document: "文件",
  review: "審核單",
  ecr: "ECR",
  ecn: "ECN",
  user: "使用者",
  project: "專案",
  transmittal: "發圖單",
  recipient: "收件單位",
  category: "分類",
  group: "群組",
  workflow: "審核流程",
  delegation: "代理人",
  part: "外購件",
  part_class: "外購件分類",
  vendor: "供應商",
  api_key: "API 金鑰",
  cad: "CAD Worker",
  system: "系統",
  legacy_import: "舊系統匯入",
  sales_request: "需求單",
  sales_order: "訂單",
  // 工作
  work_task: "工作",
  weekly_report: "週報",
  overtime: "加班",
  timesheet: "工時",
  // 設計開發
  inquiry: "客戶詢價",
  knowledge: "設計知識搜尋",
  knowledge_saved: "收藏的搜尋",
  knowledge_synonym: "同義詞",
  requirement: "需求追溯",
  lesson: "設計經驗",
  calc_run: "機構計算",
  calc_pack: "計算包",
  common_fit: "常用配合",
  cam_case: "凸輪案例",
  tolerance_stack: "公差分析",
  fmea: "DFMEA",
  dfm_rule: "DFM 規則",
  cost_estimate: "成本估算單",
  // 圖面、審核與變更
  number: "圖號",
  number_rule: "圖號規則",
  drawing_rule: "標註規則",
  glossary_term: "對照詞庫",
  translation: "多語品名",
  self_check: "自檢",
  checklist: "送審檢查表",
  design_review: "設計審查",
  gate_template: "閘門範本",
  paper_copy: "紙本圖",
  submittal: "廠商送審",
  eol_case: "停產處理案",
  // 品質
  prototype_build: "試作",
  prototype_issue: "試作問題",
  inspection: "檢驗單",
  control_plan: "管制計畫",
  gauge: "量具與治具",
  spc_characteristic: "SPC 管制項目",
  precision_test: "精度檢驗",
  comp_job: "分度補償",
  quality_issue: "品質異常",
  // 生產、現場與服務
  work_instruction: "作業指導書",
  assembly_record: "組裝紀錄",
  preload_record: "預壓調整紀錄",
  clamp_test: "夾緊測試",
  lube_oil: "油品",
  lube_record: "潤滑紀錄",
  param_template: "控制器參數範本",
  machine: "機台",
  service_order: "服務工單",
  field_report: "現場回報",
  spare_quote: "備品報價單",
  // 料件
  item: "料號",
  item_family: "零件族",
  material: "材料",
  process_option: "熱處理／表面處理",
  work_center: "工作中心",
  exchange_rate: "匯率",
  erp_outbox: "ERP 事件",
  // 訓練、上線與系統
  training_path: "學習路徑",
  training_enrollment: "新人訓練",
  feedback: "意見回報",
  help: "說明文章",
  go_live: "上線驗收",
  go_live_item: "上線驗收項目",
  go_live_signoff: "上線簽核單",
  rollout: "全面上線",
  maintenance: "例行維護",
  import_plan: "舊圖匯入計畫",
  import_batch: "舊圖匯入批次",
  system_update: "系統更新",
  system_setting: "系統設定",
};

/** 版本顯示：發行版「03 版」，工作版本「03 版・第 2 次修改」 */
export function versionText(v: Pick<Version, "revision" | "iteration" | "released_at">) {
  return v.released_at ? `${v.revision} 版` : `${v.revision} 版・第 ${v.iteration} 次修改`;
}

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

/** 可以直接放在 <a href> 或 <iframe src> 的檔案網址（登入靠 HttpOnly Cookie，網址不帶憑證） */
export function fileUrl(docId: number, versionId: number, kind: "download" | "preview" | "thumbnail" | "original") {
  if (kind === "thumbnail") return `/api/documents/${docId}/versions/${versionId}/thumbnail`;
  const q = kind === "preview" ? "?inline=true" : kind === "original" ? "?original=true" : "";
  return `/api/documents/${docId}/versions/${versionId}/download${q}`;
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
  required?: boolean;
}
export interface PartClass {
  id: number;
  name: string;
  description: string;
  spec_fields: SpecField[];
  // P58 標準件規格化
  code?: string;
  name_template?: string;
  model_template?: string;
  keywords?: string;
  series?: { values?: Record<string, (number | string)[]>; rows?: Record<string, number | string>[] } | null;
  parse_patterns?: string[] | null;
  is_builtin?: boolean;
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
  weight?: number | null;
  lead_time_days: number | null;
  unit: string;
  status: PartStatus;
  notes: string;
  erp?: ErpState | null;
  created_by: UserBrief;
  created_at: string;
  updated_at: string;
  documents: { role: PartDocRole; document: Doc }[];
  preference?: Preference;
  preference_note?: string;
  alt_number?: string;
  uses?: number | null;
  lifecycle?: Lifecycle;
  eol_notice_date?: string | null;
  last_buy_date?: string | null;
  obsolete_date?: string | null;
  spare_category?: SpareCategory | "";
  std_status?: StdStatus;
  std_reason?: string;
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

// ---------------------------------------------------------------- P3：發行流程

export type StepMode = "any" | "all";
export type ReviewKind = "release" | "ecr";
export type ReviewStatus = "in_progress" | "approved" | "rejected" | "cancelled" | "returned";
export type StepStatus = "waiting" | "active" | "approved" | "rejected";
export type ECRStatus = "draft" | "in_review" | "approved" | "rejected" | "closed" | "returned";
export type ECNStatus = "open" | "closed";

export interface Group {
  id: number;
  name: string;
  description: string;
  members: UserBrief[];
  /** 對應的 AD 群組 DN；有設定時成員由 AD 同步 */
  ldap_group: string | null;
  /** 有設定模組權限的群組才是職務；空的只用於審核流程 */
  permissions: Partial<Record<ModuleKey, PermLevel>>;
}
export interface WorkflowTemplate {
  id: number;
  name: string;
  description: string;
  is_default: boolean;
  steps: WorkflowStep[];
  projects: string[];
}
/** 關卡套用條件：每一項空的代表不限 */
export interface StepCondition {
  kinds: ReviewKind[];
  doc_types: DocType[];
  project_ids: number[];
  /** 這些屬性都有填（P11） */
  attrs_filled?: string[];
  /** 這些屬性都沒填 */
  attrs_empty?: string[];
}
export interface WorkflowStep {
  id: number;
  order: number;
  name: string;
  groups: { group: { id: number; name: string }; mode: StepMode }[];
  condition: StepCondition;
}
export interface Delegation {
  id: number;
  user: UserBrief;
  delegate: UserBrief;
  starts_on: string;
  ends_on: string;
  note: string;
  created_by: UserBrief;
  created_at: string;
  active: boolean;
}
export interface DocRef {
  id: number;
  doc_number: string;
  title: string;
  doc_type: DocType;
  state: DocState;
  revision: string;
}
export interface VersionRef {
  id: number;
  label: string;
  revision: string;
  full_number: string;
  filename: string;
  released_at: string | null;
}
export interface ReviewBrief {
  id: number;
  number: string;
  kind: ReviewKind;
  title: string;
  status: ReviewStatus;
  template_name: string;
  current_step_name: string | null;
  submitted_by: UserBrief;
  created_at: string;
  closed_at: string | null;
  /** 待辦：我代理簽核的人 */
  acting_for?: UserBrief[];
  /** 未結案的審查意見（P20） */
  open_markups?: number;
}
export interface ReviewStep {
  id: number;
  order: number;
  name: string;
  groups: { group: { id: number; name: string }; mode: StepMode; done: boolean }[];
  status: StepStatus;
  round: number;
  approvers: UserBrief[];
  decisions: ReviewDecision[];
  delegations: { user: UserBrief; delegate: UserBrief; ends_on: string }[];
}
export type DecisionKind = "approve" | "reject" | "return_step" | "return_submitter";
export interface ReviewDecision {
  id: number;
  user: UserBrief;
  on_behalf_of: UserBrief | null;
  decision: DecisionKind;
  comment: string;
  decided_at: string;
  round: number;
  /** 退回到第幾關（order） */
  return_to: number | null;
}
export const DECISIONS: Record<DecisionKind, { label: string; color: string }> = {
  approve: { label: "核准", color: "green" },
  return_step: { label: "退回", color: "orange" },
  return_submitter: { label: "退回修改", color: "orange" },
  reject: { label: "不同意並結案", color: "red" },
};
export interface Review extends ReviewBrief {
  comment: string;
  steps: ReviewStep[];
  items: { document: DocRef; version: VersionRef; base_version_id: number | null; titleblock: TitleblockSummary | null }[];
  ecr: ECRBrief | null;
  ecn: { id: number; number: string } | null;
  can_decide: boolean;
  /** 可以用誰的身分簽（自己排第一） */
  acting_options: UserBrief[];
  can_cancel: boolean;
  can_resubmit: boolean;
  /** 可以退回到的關卡 */
  returnable_steps: { order: number; name: string }[];
  /** 退回修改中：退回的那筆紀錄 */
  returned: ReviewDecision | null;
  /** 有未結案標註時是否擋住核准 */
  markup_block: boolean;
  can_markup: boolean;
  warnings: string[];
  /** 送審前檢查快照（P32） */
  checklist?: ReviewChecklist | null;
}
export interface ECRBrief {
  id: number;
  number: string;
  title: string;
  status: ECRStatus;
  priority: string;
  raised_by: UserBrief;
  created_at: string;
}
export interface ECNBrief {
  id: number;
  number: string;
  title: string;
  status: ECNStatus;
  executed_at: string | null;
  ecr: { id: number; number: string } | null;
  created_by: UserBrief;
  created_at: string;
  closed_at: string | null;
  /** P44：生效與處置 */
  effectivity_text: string;
  effective: boolean;
  disposition_total: number;
  disposition_open: number;
}
export interface ECR extends ECRBrief {
  reason: string;
  before_text: string;
  after_text: string;
  description: string;
  project: Project | null;
  documents: DocRef[];
  notices: ECNBrief[];
  reviews: ReviewBrief[];
  prototype_issues?: { id: number; number: string; title: string; build_id: number; build_code: string; status: string; status_label: string }[];
  ai_summary: EcrAiSummary | null;
  checklist: EcrChecklist;
}
export interface ECN extends ECNBrief {
  description: string;
  items: { document: DocRef; from_revision: string; from_version_id: number | null; to_version: VersionRef | null; done: boolean }[];
  reviews: ReviewBrief[];
  ecr_checklist: EcrChecklist | null;
}

// P90 設計變更影響 AI 分析
export type EcrLevel = "low" | "medium" | "high";
export type EcrArea = "drawing" | "bom" | "calc" | "quality" | "production" | "machine" | "supplier";
export type EcrPhase = "review" | "execute" | "after";
export const ECR_LEVEL: Record<EcrLevel, { label: string; color: string }> = {
  low: { label: "低", color: "green" },
  medium: { label: "中", color: "orange" },
  high: { label: "高", color: "red" },
};
export const ECR_AREA: Record<EcrArea, string> = {
  drawing: "圖面",
  bom: "BOM／料號",
  calc: "計算與強度",
  quality: "品質與管制",
  production: "生產與庫存",
  machine: "出貨機台與售後",
  supplier: "供應商與發圖",
};
export const ECR_PHASE: Record<EcrPhase, { label: string; color: string }> = {
  review: { label: "ECR 審核", color: "blue" },
  execute: { label: "ECN 執行", color: "purple" },
  after: { label: "生效後", color: "cyan" },
};
export interface EcrRef {
  type: string;
  id: number;
  number: string;
  link: string;
}
export interface EcrAiSummary {
  level: EcrLevel;
  text: string;
  areas: { area: EcrArea; text: string; refs: EcrRef[] }[];
  history: { note: string; refs: EcrRef[] }[];
  review_id: number;
  by: string;
  at: string;
}
export interface EcrCheckItem {
  id: string;
  text: string;
  phase: EcrPhase;
  refs: EcrRef[];
  source: "ai" | "manual";
  done: boolean;
  done_by: string;
  done_at: string | null;
  note: string;
}
export interface EcrChecklist {
  items: EcrCheckItem[];
  total: number;
  done: number;
  open_execute: number;
}
export interface EcrAiReview {
  id: number;
  ecr_id: number;
  status: "draft" | "applied" | "dismissed";
  data: {
    level: EcrLevel;
    summary: string;
    areas: { area: EcrArea; text: string; refs: number[] }[];
    checks: { text: string; phase: EcrPhase; refs: number[] }[];
    history: { ref: number; note: string }[];
    add_docs: { doc: string; reason: string }[];
  };
  sources: CamReviewSource[];
  candidates: { d: string; id: number; number: string; title: string; reason: string }[];
  provider: string;
  model: string;
  applied: Record<string, unknown> | null;
  created_by: string;
  created_at: string | null;
  decided_by: string;
  decided_at: string | null;
}
export interface EcrAiRun {
  review: EcrAiReview | null;
  manual: ManualPayload | null;
}
export interface EcrAiCurrent {
  draft: EcrAiReview | null;
  history: EcrAiReview[];
  summary: EcrAiSummary | null;
  checklist: EcrChecklist;
}
export interface Notification {
  id: number;
  title: string;
  body: string;
  link: string;
  read_at: string | null;
  created_at: string;
}

export const STEP_MODES: Record<StepMode, string> = { any: "任一人核准", all: "全部成員核准" };

export const REVIEW_KINDS: Record<ReviewKind, string> = { release: "文件發行", ecr: "變更申請" };

export const REVIEW_STATUS: Record<ReviewStatus, { label: string; color: string }> = {
  in_progress: { label: "審核中", color: "orange" },
  approved: { label: "已核准", color: "green" },
  rejected: { label: "已退回", color: "red" },
  cancelled: { label: "已撤回", color: "default" },
  returned: { label: "退回修改", color: "volcano" },
};

export const ECR_STATUS: Record<ECRStatus, { label: string; color: string }> = {
  draft: { label: "草稿", color: "default" },
  in_review: { label: "審核中", color: "orange" },
  approved: { label: "已核准", color: "green" },
  rejected: { label: "已退回", color: "red" },
  closed: { label: "已結案", color: "purple" },
  returned: { label: "退回修改", color: "volcano" },
};

export const ECN_STATUS: Record<ECNStatus, { label: string; color: string }> = {
  open: { label: "進行中", color: "blue" },
  closed: { label: "已結案", color: "purple" },
};

export const PRIORITIES: Record<string, { label: string; color: string }> = {
  low: { label: "低", color: "default" },
  normal: { label: "一般", color: "blue" },
  high: { label: "高", color: "orange" },
  urgent: { label: "緊急", color: "red" },
};

// ---------------------------------------------------------------- P4：BOM、ERP

export interface BomDocBrief {
  id: number;
  number: string;
  title: string;
  doc_type: DocType;
  state: DocState;
  revision: string;
  released_revision: string | null;
  base_number?: string | null;
}
export interface BomPartBrief {
  id: number;
  number: string;
  title: string;
  status: PartStatus;
  manufacturer: string;
  model_no: string;
  vendor: string;
}
export type BomKind = "document" | "part" | "unresolved";
export interface BomNode {
  line_id: number;
  level: number;
  path: string;
  find_no: string;
  quantity: number;
  total_quantity: number;
  unit: string;
  note: string;
  source: string;
  kind: BomKind;
  number: string;
  name: string;
  raw_number: string;
  raw_name: string;
  document: BomDocBrief | null;
  part: BomPartBrief | null;
  revision: string | null;
  released: boolean | null;
  vendor: string;
  cycle: boolean;
  has_bom: boolean;
  /** 組合件還在使用舊檔名的零件（沒有時是 null） */
  uses?: { used: string; newer: string; used_file: string; newer_file: string; inferred: boolean } | null;
  children: BomNode[];
  preference?: Preference;
  preference_note?: string;
  alt_number?: string;
  alt?: ReuseAlt | null;
  lifecycle?: Lifecycle | null;
  lifecycle_label?: string;
  lifecycle_message?: string;
  lifecycle_suggest?: string;
  last_buy_date?: string | null;
}
export interface BomTree {
  document: BomDocBrief;
  version_id: number;
  version_label: string;
  revision: string;
  number: string;
  released: boolean;
  editable: boolean;
  bom_source: string;
  bom_updated_at: string | null;
  unresolved: number;
  outdated?: number;
  lines: BomNode[];
  warnings?: string[];
}
export interface BomLineInput {
  find_no: string;
  quantity: number;
  unit: string;
  note: string;
  child_document_id: number | null;
  child_part_id: number | null;
  number: string;
  name: string;
}
export interface BomPreviewRow {
  find_no: string;
  number: string;
  name: string;
  quantity: number;
  unit: string;
  note: string;
  document: BomDocBrief | null;
  part: BomPartBrief | null;
  is_assembly: boolean;
}
export type BomSubStatus = "missing" | "self" | "locked" | "new" | "same" | "diff";
export const BOM_SUB_STATUS: Record<BomSubStatus, { label: string; color?: string }> = {
  new: { label: "新增", color: "green" },
  same: { label: "相同" },
  diff: { label: "有差異", color: "orange" },
  locked: { label: "不能修改", color: "default" },
  missing: { label: "找不到文件", color: "red" },
  self: { label: "略過" },
};
export interface BomSubassemblyPlan {
  number: string;
  name: string;
  path: string;
  status: BomSubStatus;
  reason: string;
  document: BomDocBrief | null;
  rows: BomPreviewRow[];
  unresolved: number;
  diff: { added: number; removed: number; changed: number } | null;
  default_selected: boolean;
}
export interface BomImportResult {
  committed: boolean;
  top: string;
  notes: string[];
  rows: BomPreviewRow[];
  unresolved: number;
  subassemblies: BomSubassemblyPlan[];
  missing: number;
  written: string[];
}
export type BomSearchItem = (({ kind: "document" } & BomDocBrief) | ({ kind: "part" } & BomPartBrief)) & ReuseMark & { uses?: number };
export interface WhereUsedEntry extends BomDocBrief {
  version_label: string;
  version_released: boolean;
  quantity: number;
  unit: string;
  cycle: boolean;
  used_in: WhereUsedEntry[];
}
export type ApiKeyScope = "erp" | "cad_worker";
export const API_KEY_SCOPES: Record<ApiKeyScope, string> = { erp: "ERP 查詢", cad_worker: "CAD Worker" };
export interface ApiKey {
  id: number;
  name: string;
  prefix: string;
  scopes: ApiKeyScope[];
  is_active: boolean;
  created_by: string;
  created_at: string;
  last_used_at: string | null;
  key?: string;
}

export const BOM_KINDS: Record<BomKind, { label: string; color: string }> = {
  document: { label: "文件", color: "blue" },
  part: { label: "外購件", color: "cyan" },
  unresolved: { label: "未對應", color: "red" },
};
export const BOM_SOURCES: Record<string, string> = {
  manual: "手動編輯",
  excel: "Excel 匯入",
  step: "STEP 解析",
  cad: "CAD Worker",
};

/** 需要登入的下載網址（可放在 <a href>）；登入靠 HttpOnly Cookie，網址不帶憑證 */
export function authUrl(path: string) {
  return path;
}

/** 上傳表單（multipart） */
export async function apiForm<T>(path: string, form: FormData): Promise<T> {
  return api<T>(path, { method: "POST", body: form });
}

// ---------------------------------------------------------------- AI 輔助（P5）

export type AiFeature = "ask" | "vision" | "extract" | "summary" | "translate" | "cam" | "ecr" | "dr" | "training" | "inquiry" | "wi";
export type AiMode = "off" | "manual" | "api";
export interface AiStatus {
  features: Record<AiFeature, { provider: string; mode: AiMode; label: string; state: "off" | "ok" | "local" | "blocked"; blocked: string[] }>;
  local: boolean;
  local_vision: boolean;
  cloud_data: string[];
  needs_review: boolean;
  embedding: boolean;
  auto_extract: boolean;
}
export interface ManualPayload {
  task: "ask" | "extract" | "summary" | "precheck" | "translate" | "cam_review" | "cam_merge" | "ecr_review" | "dr_prep" | "dr_minutes" | "gate_check" | "training_quiz" | "inquiry_eval" | "wi_draft";
  prompt: string;
  expects_json: boolean;
  schema: Record<string, unknown> | null;
  attachments: string[];
  target: { type: string; id: number; key?: string; kind?: string } | null;
}
// P107：AI 助理對話
export type AiPrefer = "auto" | "local" | "cloud";
export type AiTargetType = "document" | "project" | "ecr" | "quality";
export interface ChatSource {
  n: number;
  type: KnowledgeType | "project";
  type_label: string;
  id: number;
  number: string;
  title: string;
  link: string;
  page?: number | null;
  text: string;
  status_label?: string;
  document_id?: number;
  version_id?: number;
  revision?: string;
  outdated: boolean;
}
export interface ChatImage {
  version_id: number;
  document_id?: number;
  page: number;
  box: number[] | null;
  label: string;
  link?: string;
  url: string;
  outdated?: boolean;
}
export interface ChatTurn {
  id: number;
  conversation_id: number;
  question: string;
  prefer: AiPrefer;
  status: "queued" | "running" | "done" | "error" | "cancelled";
  stage: "" | "search" | "answer";
  answer: string;
  error: string;
  notice: string;
  sources: ChatSource[];
  cited: number[];
  checks: { text: string; kind: "number" | "model" | "standard" }[];
  manual: ManualPayload | null;
  provider: string;
  model: string;
  cloud: boolean;
  data_labels: string;
  rating: "" | "good" | "bad";
  reported: boolean;
  hidden: string | null;
  images: ChatImage[];
  created_at: string;
}
export interface ChatBrief {
  id: number;
  title: string;
  target_type: AiTargetType | "";
  target_id: number | null;
  updated_at: string;
}
export interface ChatScope {
  types: KnowledgeType[];
  project_id: number | null;
  open_only: boolean;
}
export interface ChatConversation extends ChatBrief {
  scope: ChatScope;
  target_title: string;
  cloud_locked: boolean;
  locked_by: string;
  turns: ChatTurn[];
}
export interface ChatStats {
  days: number;
  questions: number;
  not_found: number;
  errors: number;
  good: number;
  bad: number;
  cloud: number;
  reports: {
    id: number;
    user: string;
    reported_at: string;
    done: boolean;
    note: string;
    question: string;
    hidden: string | null;
    answer: string;
    sources: ChatSource[];
    checks: ChatTurn["checks"];
  }[];
}
export interface AiSource {
  n: number;
  document_id: number;
  version_id: number;
  number: string;
  title: string;
  doc_type: DocType;
  revision: string;
  released: boolean;
  page: number;
  text: string;
}
export interface AskResult {
  answer: string;
  sources: AiSource[];
  cited: number[];
  provider?: string;
  model?: string;
  manual?: ManualPayload;
}
export type KnowledgeType = "document" | "calc" | "mech" | "lesson" | "quality" | "ecr" | "ecn" | "field" | "fmea" | "proto" | "review" | "cam";
export interface KnowledgeHit {
  type: KnowledgeType;
  type_label: string;
  id: number;
  number: string;
  title: string;
  snippet: string;
  status: string;
  status_label: string;
  date: string | null;
  link: string;
  page: number | null;
  extra: Record<string, unknown>;
  score: number;
  match: "keyword" | "semantic" | "both";
  n?: number;
}
export interface KnowledgeSearch {
  q: string;
  terms: string[];
  expanded: string[];
  total: number;
  counts: Partial<Record<KnowledgeType, number>>;
  results: KnowledgeHit[];
  semantic: boolean;
  semantic_error?: string;
  query_id: number | null;
}
export interface KnowledgeSynonym {
  id: number;
  terms: string[];
  note: string;
  updated_at: string | null;
}
export interface KnowledgeSaved {
  id: number;
  q: string;
  types: KnowledgeType[];
  title: string;
  shared: boolean;
  mine: boolean;
  owner: string;
  can_delete: boolean;
  created_at: string;
}
export interface KnowledgeStats {
  since: string;
  until: string;
  searches: number;
  users: number;
  zero_count: number;
  click_rate: number | null;
  avg_rank: number | null;
  semantic_rate: number | null;
  top: { q: string; count: number; zero: number }[];
  zero: { q: string; count: number }[];
  by_source: { type: KnowledgeType; label: string; count: number }[];
  weekly: { week: string; count: number }[];
}
export interface KnowledgeVectorStatus {
  enabled: boolean;
  model: string;
  records: number;
  vectors: number;
  pending: number;
  types: { type: KnowledgeType; label: string; records: number; vectors: number; pending: number; blocked?: boolean }[];
}
export interface KnowledgeAnswer {
  answer: string;
  sources: KnowledgeHit[];
  cited: number[];
  provider?: string;
  model?: string;
  manual?: ManualPayload;
}
export interface AiSuggestion {
  id: number;
  target_type: "document" | "part";
  target_id: number;
  version_id: number | null;
  field: string;
  label: string;
  value: string;
  current_value: string;
  status: "pending" | "accepted" | "rejected";
  provider: string;
  created_at: string;
}
export interface ExtractCheck {
  label: string;
  extracted: string;
  system: string;
  match: boolean;
}
export interface ExtractResult {
  suggestions?: AiSuggestion[];
  checks?: ExtractCheck[];
  manual?: ManualPayload;
}
export interface BomDiffRow {
  number: string;
  name: string;
  quantity: number;
  unit: string;
  find_no: string;
  from_quantity?: number;
  from_unit?: string;
}
export interface VersionDiffSide {
  id: number;
  revision: string;
  label: string;
  number: string;
  filename: string;
  comment: string;
  released: boolean;
  created_at: string;
}
export interface VersionDiff {
  document: { id: number; number: string; title: string };
  from: VersionDiffSide | null;
  to: VersionDiffSide;
  file_changed: boolean;
  filename_changed: boolean;
  bom: { added: BomDiffRow[]; removed: BomDiffRow[]; changed: BomDiffRow[] };
  has_bom: boolean;
  new_comments?: string[];
}
export interface EcnSummary {
  diffs: VersionDiff[];
  facts: string;
  draft: string;
  ai: boolean;
  manual: ManualPayload | null;
  error: string | null;
}
export interface PrecheckFinding {
  document_id: number;
  number: string;
  level: "error" | "warning" | "info";
  code: string;
  message: string;
  basis: string;
}
export interface PrecheckResult {
  checked: number;
  findings: PrecheckFinding[];
  manual: ManualPayload[];
  ai_error: string | null;
}
export interface SimilarItem extends ReuseMark {
  uses?: number;
  id: number;
  number: string;
  title: string;
  score: number;
  reasons: string[];
  // 文件
  doc_type?: DocType;
  state?: DocState;
  version_id?: number | null;
  has_thumbnail?: boolean;
  // 外購件
  manufacturer?: string;
  model_no?: string;
  status?: PartStatus;
  class_name?: string;
}

export const FINDING_LEVELS: Record<PrecheckFinding["level"], { label: string; color: string }> = {
  error: { label: "錯誤", color: "red" },
  warning: { label: "警告", color: "orange" },
  info: { label: "提示", color: "blue" },
};

// ---------------------------------------------------------------- 首頁與報表（P14）

export interface DashReview {
  id: number;
  number: string;
  title: string;
  kind: ReviewKind;
  status: ReviewStatus;
  step: string | null;
  submitted_by: string;
  created_at: string;
  acting_for: string[];
}
export interface DashDoc {
  id: number;
  number: string;
  title: string;
  doc_type: DocType;
  state: DocState;
}
export interface Dashboard {
  /** P104：管理員看得到還有幾位待設定職務 */
  users_need_job: number;
  counts: {
    pending: number;
    returned: number;
    checkouts: number;
    ecrs: number;
    ecns: number;
    unread: number;
    tasks: number;
    tasks_overdue: number;
    overtime_to_approve?: number;
    weekly_to_finalize?: number;
    deliverables: number;
    deliverables_overdue: number;
    transmittals: number;
    transmittals_overdue: number;
    /** 我預約、即將到期或已過期的圖號（P21） */
    numbers_expiring?: number;
    /** 我負責的未結現場回報（P26） */
    field_reports?: number;
    /** 我負責的未結設計審查待辦（P36） */
    dr_actions?: number;
    dr_actions_overdue?: number;
    training_left?: number;
    training_confirm?: number;
    training_sign?: number;
    inquiry_eval?: number;
    inquiry_overdue?: number;
    /** P109：待派工需求單、待我確認／補充的需求單、待核對與有狀況的訂單 */
    requests_to_dispatch?: number;
    requests_to_confirm?: number;
    requests_need_info?: number;
    orders_to_check?: number;
    orders_wrong?: number;
    orders_at_risk?: number;
    /** 待我簽核的閘門、我負責的閘門附帶條件（P57） */
    gates_to_sign?: number;
    gate_conditions?: number;
    gate_conditions_overdue?: number;
    go_live?: number;
    feedback?: number;
    feedback_replies?: number;
    /** 我負責或代理、需要處理的例行維護（P71） */
    maintenance_due?: number;
    assembly_open?: number;
    ship_packages_pending?: number;
    service_assigned?: number;
    warranty_expiring?: number;
    quality_mine?: number;
    quality_actions?: number;
    quality_to_approve?: number;
    quality_vendor_replied?: number;
    gauges_due?: number;
    gauges_borrowed?: number;
    fixtures_review?: number;
    /** 未處理的 SPC 異常（P80） */
    spc_alarms?: number;
    /** 我建立或發行、需重新確認的管制計畫（P81） */
    control_plans_review?: number;
    /** 我負責的機台中，目前參數版本有重要參數偏離範本的（P83） */
    machine_params_deviation?: number;
    import_plans_due?: number;
    signoff_pending?: number;
    /** 我負責、即將到期或逾期的複審（P27） */
    periodic_review?: number;
    /** 待我審查的廠商送審（P30） */
    submittals?: number;
    submittals_overdue?: number;
    /** 我要追回收的舊版紙本、我借的正本（P31） */
    paper_recall?: number;
    paper_loans?: number;
  };
  paper_recall?: PaperCopyBrief[];
  paper_loans?: (PaperCopyBrief & { role: "borrower" | "lender" })[];
  machine_params_deviation?: { machine_id: number; serial: string; version: number; critical_count: number; deviation_count: number }[];
  field_reports?: FieldReport[];
  periodic_review?: PeriodicReviewDoc[];
  submittals?: (SubmittalBrief & { role: "reviewer" | "co_reviewer" | "creator" })[];
  tasks: TaskBrief[];
  deliverables: Deliverable[];
  transmittals: TransmittalBrief[];
  pending: DashReview[];
  returned: DashReview[];
  checkouts: (DashDoc & { checked_out_at: string; days: number; note: string | null })[];
  ecrs: { id: number; number: string; title: string; status: ECRStatus; priority: string }[];
  ecns: { id: number; number: string; title: string; created_at: string }[];
  released: (DashDoc & { version_id: number; revision: string; released_at: string })[];
  delegations: { role: "delegate" | "owner"; user: string; delegate: string; starts_on: string; ends_on: string }[];
}

export type StateCounts = Record<DocState, number>;
export interface ProjectProgress {
  project_id: number;
  code: string;
  name: string;
  total: number;
  states: StateCounts;
  types: Partial<Record<DocType, StateCounts>>;
  release_ratio: number | null;
  deliverables: DeliverableStats | null;
  unreleased: (DashDoc & { revision: string; updated_at: string })[];
}
export interface ReviewReport {
  total: number;
  status: Record<"in_progress" | "returned" | "approved" | "rejected" | "cancelled", number>;
  approval_rate: number | null;
  duration: { count: number; avg_days: number | null; median_days: number | null; max_days: number | null };
  steps: { step: string; count: number; avg_days: number | null; max_days: number | null }[];
  stuck_days: number;
  stuck: { id: number; number: string; title: string; step: string; waiting_days: number; groups: string[]; submitted_by: string }[];
}
export interface ChangeReport {
  ecr_total: number;
  ecr_matrix: Record<ECRStatus, Record<"urgent" | "high" | "normal" | "low", number>>;
  ecn_opened: number;
  ecn_closed: number;
  ecn_avg_close_days: number | null;
  open_ecrs: { id: number; number: string; title: string; status: ECRStatus; priority: string; raised_by: string; age_days: number }[];
  open_ecns: { id: number; number: string; title: string; documents: number; released: number; age_days: number }[];
}
export interface ReportSummary {
  start: string;
  end: string;
  project_id: number | null;
  timezone: string;
  /** P104：職務看不到、所以沒有統計的模組名稱 */
  hidden: string[];
  projects: ProjectProgress[];
  reviews: ReviewReport;
  changes: ChangeReport;
  trend: { months: string[]; series: Record<"documents" | "releases" | "reviews" | "ecns", number[]> };
  deliverables: DeliverableReport;
  /** 現場回報統計（P28） */
  field_reports?: FieldReportStats;
  /** P73：畫面清單被截斷時的完整筆數，鍵為「區塊.清單」，例 changes.open_ecrs */
  list_totals?: Record<string, number>;
}

export interface FieldReportDayStat {
  count: number;
  avg_days: number | null;
  median_days: number | null;
  max_days: number | null;
}
export interface FieldReportStats {
  total: number;
  status: Record<FieldReportStatus, number>;
  converted_ratio: number | null;
  old_version: number;
  old_version_ratio: number | null;
  with_photos_ratio: number | null;
  response: FieldReportDayStat;
  resolve: FieldReportDayStat;
  slow_response: number;
  slow_response_days: number;
  categories: { category: string; label: string; count: number; converted: number; avg_resolve_days: number | null }[];
  documents: { id: number; doc_number: string; title: string; count: number; open: number; converted: number; old_version: number }[];
  projects: { project_id: number; code: string; name: string; count: number; open: number }[];
  sources: { source: string; count: number; converted: number }[];
  handlers: { user: string; count: number; open: number; avg_resolve_days: number | null }[];
  unassigned: number;
  trend: { months: string[]; new: number[]; closed: number[] };
  open: {
    id: number;
    number: string;
    doc_number: string;
    title: string;
    revision: string;
    category_label: string;
    status: FieldReportStatus;
    assignee: string | null;
    age_days: number;
    old_version: boolean;
  }[];
}

// ---------------------------------------------------------------- 圖面版本比對（P15）

export interface CompareRegion {
  x: number;
  y: number;
  w: number;
  h: number;
  kind: "added" | "removed" | "changed";
  pixels: number;
}
export interface ComparePage {
  index: number;
  status: "same" | "changed" | "only_a" | "only_b";
  width: number;
  height: number;
  shift: { dx: number; dy: number };
  regions: CompareRegion[];
}
export interface CompareVersion {
  id: number;
  label: string;
  revision: string;
  filename: string;
  released_at: string | null;
}
export interface VisualCompare {
  from: CompareVersion;
  to: CompareVersion;
  pages_a: number;
  pages_b: number;
  truncated: boolean;
  max_pages: number;
  pages: ComparePage[];
  sources: Record<"a" | "b", { name: string; kind: "original" | "rendition" }>;
}

// ---------------------------------------------------------------- 專案交付清單（P16）

export type DeliverableStatus = "not_started" | "in_work" | "in_review" | "done" | "waived";
export const DELIVERABLE_STATUS: Record<DeliverableStatus, { label: string; color: string }> = {
  not_started: { label: "未開始", color: "default" },
  in_work: { label: "進行中", color: "blue" },
  in_review: { label: "審核中", color: "orange" },
  done: { label: "已完成", color: "green" },
  waived: { label: "不需交付", color: "default" },
};
export interface Deliverable {
  id: number;
  project_id: number;
  project: { id: number; code: string; name: string };
  sort: number;
  milestone: string;
  doc_number: string;
  doc_type: DocType | null;
  title: string;
  owner: UserBrief | null;
  start_date: string | null;
  due_date: string | null;
  waived: boolean;
  note: string;
  /** P105 所屬工作 */
  task: { id: number; title: string } | null;
  document: { id: number; number: string; title: string; doc_type: DocType; state: DocState; revision: string } | null;
  status: DeliverableStatus;
  done_on: string | null;
  overdue: boolean;
  overdue_days: number;
  late: boolean;
  days_left: number | null;
  transmittal?: { id: number; number: string; reply_code: ReplyCode | ""; revision: string; issued_on: string | null } | null;
}
export interface DeliverableStats {
  total: number;
  done: number;
  overdue: number;
  ratio: number | null;
}
export interface DeliverableGroup {
  name: string;
  total: number;
  done: number;
  overdue: number;
}
export interface DeliverableSummary extends DeliverableStats {
  status: Record<DeliverableStatus, number>;
  late: number;
  milestones: DeliverableGroup[];
  owners: DeliverableGroup[];
}
export interface DeliverableList {
  items: Deliverable[];
  summary: DeliverableSummary;
  today: string;
}
export interface DeliverableImportRow {
  row: number;
  action: "create" | "update" | "error";
  errors: string[];
  doc_number: string;
  title: string;
  doc_type: DocType | null;
  owner: string;
  start_date: string | null;
  due_date: string | null;
  milestone: string;
  note: string;
}
export interface DeliverableImport {
  rows: DeliverableImportRow[];
  notes: string[];
  counts: Record<"create" | "update" | "error", number>;
  committed?: { created: number; updated: number; skipped: number };
}
export interface DeliverableReport {
  due: number;
  on_time: number;
  late: number;
  open: number;
  on_time_rate: number | null;
  overdue: {
    id: number;
    project: { id: number; code: string; name: string };
    doc_number: string;
    title: string;
    owner: string;
    due_date: string;
    overdue_days: number;
    status: DeliverableStatus;
  }[];
}

// ---------------------------------------------------------------- P17 發圖單
export type TransmittalPurpose = "for_approval" | "for_construction" | "for_reference" | "for_quotation";
export type TransmittalStatus = "draft" | "issued" | "replied" | "cancelled";
export type ReplyCode = "A" | "B" | "C" | "D";
export const TRANSMITTAL_PURPOSE: Record<TransmittalPurpose, string> = {
  for_approval: "送審核可",
  for_construction: "製造／加工",
  for_reference: "參考",
  for_quotation: "報價",
};
export const TRANSMITTAL_STATUS: Record<TransmittalStatus, { label: string; color: string }> = {
  draft: { label: "草稿", color: "default" },
  issued: { label: "已發出", color: "blue" },
  replied: { label: "已回覆", color: "green" },
  cancelled: { label: "作廢", color: "default" },
};
export const REPLY_CODES: Record<ReplyCode, { label: string; color: string }> = {
  A: { label: "A 核可", color: "green" },
  B: { label: "B 依意見修改後核可", color: "gold" },
  C: { label: "C 退回修改", color: "red" },
  D: { label: "D 僅供參考", color: "default" },
};
export const TRANSMITTAL_FORMATS: Record<string, string> = { pdf: "PDF", original: "原檔", both: "PDF＋原檔" };
export interface Recipient {
  id: number;
  name: string;
  contact: string;
  email: string;
  phone: string;
  note: string;
  is_active: boolean;
}
export interface TransmittalBrief {
  id: number;
  number: string;
  project: { id: number; code: string; name: string } | null;
  recipient_id: number | null;
  recipient_name: string;
  recipient_contact: string;
  purpose: TransmittalPurpose;
  subject: string;
  status: TransmittalStatus;
  issued_at: string | null;
  issued_on: string | null;
  issued_by: string | null;
  reply_due: string | null;
  reply_code: ReplyCode | "";
  reply_on: string | null;
  item_count: number;
  needs_reply: boolean;
  overdue: boolean;
  superseded: boolean;
  created_by: string;
  created_at: string;
  acknowledged_at: string | null;
  portal_opened_at: string | null;
  portal_link: boolean;
  reply_source: "internal" | "portal";
}
export interface TransmittalItem {
  id: number;
  document: { id: number; number: string; title: string; doc_type: DocType; state: DocState };
  version_id: number;
  number: string;
  revision: string;
  released: boolean;
  filename: string;
  copies: number;
  note: string;
  newer_revision: string | null;
}
export interface Transmittal extends TransmittalBrief {
  note: string;
  file_format: string;
  stamp: boolean;
  reply_note: string;
  reply_filename: string;
  replied_by: string | null;
  cancel_reason: string;
  ecn: { id: number; number: string } | null;
  items: TransmittalItem[];
  portal: TransmittalPortal;
  /** 發出時自動登記的紙本（P31） */
  paper_copies?: { count: number; copies: number };
}
/** 廠商入口（P29）：發圖單的專屬連結狀態（內部看）。 */
export interface TransmittalPortal {
  url: string;
  state: "none" | "active" | "expired";
  expires_at: string | null;
  sent_at: string | null;
  opened_at: string | null;
  acknowledged_at: string | null;
  acknowledged_name: string;
  reply_source: "internal" | "portal";
  reply_name: string;
  can_email: boolean;
  recipient_email: string;
  smtp: boolean;
  enabled: boolean;
}
export interface PortalActivity {
  at: string;
  action: string;
  user: string | null;
  detail: Record<string, unknown>;
}
export interface PortalSettings {
  enabled: boolean;
  expire_days: number;
  auto_email: boolean;
}
/** 廠商入口頁（免登入）看到的發圖單。 */
export interface PortalView {
  company: string;
  number: string;
  recipient_name: string;
  recipient_contact: string;
  project: { code: string; name: string } | null;
  purpose: TransmittalPurpose;
  purpose_label: string;
  subject: string;
  note: string;
  file_format: string;
  status: TransmittalStatus;
  cancelled: boolean;
  cancel_reason: string;
  issued_on: string | null;
  issued_by: string;
  reply_due: string | null;
  expires_on: string | null;
  items: {
    id: number;
    seq: number;
    number: string;
    revision: string;
    title: string;
    copies: number;
    note: string;
    files: { n: number; name: string; kind: "pdf" | "original" }[];
    file_notes: string[];
    newer_revision: string | null;
  }[];
  acknowledged_at: string | null;
  acknowledged_name: string;
  can_reply: boolean;
  reply_codes: Record<string, string>;
  reply: { code: string; label: string; on: string; note: string; filename: string; name: string; source: string } | null;
}
export interface TransmittalList {
  items: TransmittalBrief[];
  total: number;
  counts: Record<TransmittalStatus, number>;
}
export interface DocTransmittal {
  transmittal_id: number;
  number: string;
  status: TransmittalStatus;
  purpose: TransmittalPurpose;
  recipient_name: string;
  issued_on: string | null;
  revision: string;
  copies: number;
  reply_code: ReplyCode | "";
  reply_on: string | null;
  newer_revision: string | null;
}

// ---------------------------------------------------------------- 專案時程（P18）

export interface Milestone {
  id: number;
  project_id: number;
  name: string;
  start_date: string | null;
  end_date: string | null;
  sort: number;
  note: string;
}
export interface ScheduleGroup {
  id: number | null;
  name: string;
  start_date: string | null;
  end_date: string | null;
  derived_start: string | null;
  derived_end: string | null;
  note: string;
  total: number;
  done: number;
  overdue: number;
  item_ids: number[];
  task_ids: number[];
  unassigned?: boolean;
}
export interface Schedule {
  today: string;
  range: { start: string; end: string };
  milestones: ScheduleGroup[];
  items: Deliverable[];
  tasks: ScheduleTask[];
}

// ---------------------------------------------------------------- 工作派工（P105）

export type TaskStatus = "not_started" | "in_progress" | "in_review" | "done" | "cancelled";
export const TASK_STATUS: Record<TaskStatus, { label: string; color: string }> = {
  not_started: { label: "未開始", color: "default" },
  in_progress: { label: "進行中", color: "blue" },
  in_review: { label: "待審查", color: "orange" },
  done: { label: "已完成", color: "green" },
  cancelled: { label: "已取消", color: "default" },
};
export type TaskPriority = "high" | "normal" | "low";
export const TASK_PRIORITY: Record<TaskPriority, string> = { high: "優先", normal: "一般", low: "可延後" };
export interface Person {
  id: number;
  display_name: string;
}
export interface TaskBrief {
  id: number;
  title: string;
  stage: string;
  project: { id: number; code: string; name: string; status: ProjectStatus } | null;
  owner: Person | null;
  start_date: string | null;
  due_date: string | null;
  hours: number | null;
  priority: TaskPriority;
  status: TaskStatus;
  done_on: string | null;
  overdue: boolean;
  overdue_days: number;
  late: boolean;
  days_left: number | null;
  /** 底下要完成的圖面張數；0 = 沒有連結圖面，由負責人自己回報完成 */
  units: number;
  units_done: number;
  progress: number;
  blocked: string;
  /** P109：業務退回的原因；圖面都發行了也要負責人按完成才算 */
  rework: string;
}
export interface ScheduleTask extends TaskBrief {
  item_ids: number[];
  depends_on_ids: number[];
  can_edit: boolean;
}
export interface TaskDoc {
  id: number;
  number: string;
  title: string;
  state?: DocState;
  revision?: string;
  checked_out_by?: string | null;
}
export interface WorkTask extends TaskBrief {
  note: string;
  owner: Person;
  assigned_by: Person;
  members: Person[];
  depends_on: { id: number; title: string; status: TaskStatus; due_date: string | null }[];
  waiting_for: string[];
  documents: (TaskDoc & { link_id: number; reference: boolean; revise: boolean; unit_status: DeliverableStatus | null })[];
  deliverables: { id: number; title: string; doc_number: string; document: TaskDoc | null; status: DeliverableStatus }[];
  files: { id: number; name: string; size: number; inline: boolean; by: string; at: string; can_delete: boolean }[];
  /** P109：由業務需求單派工的 */
  request: {
    id: number;
    number: string;
    kind: string;
    customer: string;
    requester: Person;
    wanted_on: string;
    visible: boolean;
    files: { id: number; name: string; size: number; inline: boolean; by: string; at: string }[];
  } | null;
  can_edit: boolean;
  can_report: boolean;
  can_link: boolean;
}
export interface TaskList {
  items: WorkTask[];
  today: string;
  can_assign: boolean;
  is_manager: boolean;
}
export interface TaskShift {
  affected: {
    id: number;
    title: string;
    owner: Person;
    start_date: string | null;
    due_date: string | null;
    new_start: string | null;
    new_due: string | null;
    days: number;
  }[];
  can_cascade: boolean;
}
export interface TaskTemplateItem {
  stage: string;
  name: string;
  note: string;
  hours: number | null;
}
export interface TaskTemplate {
  id: number;
  name: string;
  description: string;
  items: TaskTemplateItem[];
}
export interface OverviewItem extends TaskBrief {
  kind: "task" | "deliverable";
  stuck_review?: { id: number | null; number: string; submitted_on: string; days: number } | null;
}
/** 每週可用時數。請假與加班時數只給主管，其他人是 null */
export interface WeekCapacity {
  hours: number;
  leave: number | null;
  overtime: number | null;
  on_leave: boolean;
}
export interface WorkOverview {
  today: string;
  all_projects: boolean;
  counts: { open: number; overdue: number; blocked: number; stuck_review: number };
  attention: OverviewItem[];
  projects: {
    id: number;
    code: string;
    name: string;
    owner: Person | null;
    total: number;
    done: number;
    progress: number | null;
    stage: string;
    expected_end: string | null;
    undated: number;
    overdue: number;
    blocked: number;
    behind_days: number;
  }[];
  /** 暫停中的專案，不列入下面的統計 */
  paused: { id: number; code: string; name: string }[];
  weeks: string[];
  /** 排定時數低於可用時數的這個比例標示「有空」 */
  free_ratio: number;
  /** 還沒匯入國定假日的年度 */
  calendar_missing: number[];
  default_hours: number;
  people: { owner: Person; open: number; overdue: number; unscheduled: number; no_hours: number; weeks: number[]; capacity: WeekCapacity[] }[];
  done_this_week: OverviewItem[];
  due_next_week: OverviewItem[];
  /** P109：待派工的需求單與有狀況的訂單 */
  sales: {
    waiting: number;
    waiting_overdue: number;
    orders_total: number;
    orders: {
      id: number;
      number: string;
      customer: string;
      models: string;
      due_on: string;
      stage_label: string;
      risk: "ok" | "risk" | "late";
      risk_label: string;
      reasons: string[];
      sales: Person | null;
    }[];
  } | null;
}
export interface WorkloadItem {
  kind: "task" | "deliverable";
  id: number;
  project: { id: number; code: string; name: string };
  doc_number: string;
  title: string;
  due_date: string;
  status: DeliverableStatus | TaskStatus;
  overdue_days: number;
}
export interface WorkloadOwner {
  owner: { id: number; display_name: string };
  overdue: WorkloadItem[];
  weeks: WorkloadItem[][];
  later: number;
}
export interface Workload {
  today: string;
  weeks: string[];
  owners: WorkloadOwner[];
  max: number;
}

// ---------------------------------------------------------------- 料號主檔與 ERP 同步（P19）

export type ItemStatus = "draft" | "active" | "inactive";
export const ITEM_STATUS: Record<ItemStatus, { label: string; color: string }> = {
  draft: { label: "草稿", color: "default" },
  active: { label: "使用中", color: "green" },
  inactive: { label: "停用", color: "default" },
};
export type ErpStatus = "none" | "pending" | "skipped" | "sent" | "failed" | "acked" | "ack_error";
export const ERP_STATUS: Record<ErpStatus, { label: string; color: string }> = {
  none: { label: "未送出", color: "default" },
  pending: { label: "待送", color: "processing" },
  skipped: { label: "待 ERP 拉取", color: "cyan" },
  sent: { label: "已送出", color: "blue" },
  failed: { label: "失敗", color: "red" },
  acked: { label: "ERP 已確認", color: "green" },
  ack_error: { label: "ERP 回報錯誤", color: "red" },
};
export interface ErpState {
  status: ErpStatus;
  label: string;
  event_id: number | null;
  at: string | null;
  error: string;
}
export interface Item {
  id: number;
  number: string;
  name: string;
  spec: string;
  material: string;
  unit: string;
  category: string;
  weight: number | null;
  note: string;
  heat_treatment: string;
  surface_treatment: string;
  unit_cost: number | null;
  material_ref: { id: number; code: string; density: number; price_per_kg: number | null; is_active: boolean } | null;
  status: ItemStatus;
  released_revision: string;
  activated_at: string | null;
  created_by: { id: number; display_name: string } | null;
  created_at: string;
  updated_at: string;
  documents: { id: number; number: string; doc_type: DocType; state: DocState; revision: string; released_revision: string | null }[];
  erp: ErpState;
  warnings?: string[];
  preference?: Preference;
  preference_note?: string;
  alt_number?: string;
  alt?: ReuseAlt | null;
  uses?: number;
  projects?: number;
  family: FamilyBrief | null;
  params: Record<string, string | number>;
  params_text: string;
  params_label: string;
  params_missing: string[];
  params_orphans: Record<string, string | number>;
}
export interface ItemPage {
  total: number;
  items: Item[];
  categories: string[];
}
export type ItemFieldsIn = Partial<
  Pick<Item, "name" | "spec" | "material" | "unit" | "category" | "weight" | "note" | "heat_treatment" | "surface_treatment" | "unit_cost">
>;
export interface DocItem {
  applicable: boolean;
  item: Item | null;
  suggest: (ItemFieldsIn & { number: string }) | null;
  part_conflict?: boolean;
}
export interface ItemImportRow {
  row: number;
  action: "create" | "update" | "unchanged" | "error";
  errors: string[];
  changes: string[];
  number: string;
  name?: string;
  spec?: string;
  material?: string;
  unit?: string;
  category?: string;
  weight?: number | null;
  note?: string;
  family?: string | null;
  params?: string | null;
}
export interface ItemImport {
  rows: ItemImportRow[];
  counts: Record<ItemImportRow["action"], number>;
  committed?: { created: number; updated: number; skipped: number };
}
export interface OutboxEvent {
  id: number;
  entity_type: "item" | "part" | "ecn";
  entity_id: number;
  number: string;
  event: "item.upsert" | "item.inactivated" | "ecn.effectivity" | "ecn.effective";
  name: string;
  push_status: "pending" | "sent" | "failed" | "skipped";
  attempts: number;
  last_error: string;
  next_attempt_at: string | null;
  sent_at: string | null;
  acked_at: string | null;
  ack_status: "" | "ok" | "error";
  ack_message: string;
  created_at: string;
  payload: Record<string, unknown>;
}
export interface OutboxPage {
  total: number;
  items: OutboxEvent[];
  failed: number;
  push_enabled: boolean;
}

// ---------------------------------------------------------------- P20：圖面審查意見（紅線標註）

export type MarkupKind = "rect" | "cloud" | "arrow" | "line" | "text" | "pen" | "pin3d";
export type MarkupStatus = "open" | "answered" | "closed" | "rejected";
export const MARKUP_STATUS: Record<MarkupStatus, { label: string; color: string }> = {
  open: { label: "待處理", color: "red" },
  answered: { label: "已修改", color: "gold" },
  closed: { label: "已結案", color: "green" },
  rejected: { label: "不採納", color: "default" },
};
export const MARKUP_ACTION: Record<string, string> = {
  comment: "回覆",
  answered: "標為已修改",
  closed: "結案",
  rejected: "不採納",
  reopened: "重新開啟",
};
/** 座標都是頁面比例（0～1）：rect/cloud 用 x,y,w,h；arrow/line 用 x1..y2；text 用 x,y；pen 用 points */
export interface MarkupGeometry {
  x?: number;
  y?: number;
  w?: number;
  h?: number;
  x1?: number;
  y1?: number;
  x2?: number;
  y2?: number;
  points?: [number, number][];
  /** P94 3D 標註（pin3d）：模型座標、表面法向、當時視角、零件名稱 */
  p?: number[];
  n?: number[];
  view?: { pos: number[]; target: number[] };
  part?: string;
}
/** P94：版本能不能用 3D 檢視、要載入哪個檔 */
export interface ModelInfo {
  is_model: boolean;
  url?: string;
  ext?: string;
  fallback?: { url: string; ext: string } | null;
  version: { id: number; label: string };
}
export interface MarkupReply {
  id: number;
  author: UserBrief;
  text: string;
  action: string;
  created_at: string;
}
export interface Markup {
  id: number;
  document_id: number;
  document_number: string;
  document_title: string;
  version: { id: number; label: string };
  review_id: number | null;
  page: number;
  /** 「第 2 頁」或「3D：零件名稱」 */
  where: string;
  kind: MarkupKind;
  geometry: MarkupGeometry;
  color: string;
  comment: string;
  status: MarkupStatus;
  author: UserBrief;
  closed_by: UserBrief | null;
  closed_at: string | null;
  created_at: string;
  replies: MarkupReply[];
  can_edit: boolean;
  can_delete: boolean;
  can_answer: boolean;
  can_close: boolean;
  can_reopen: boolean;
}
export interface MarkupCounts {
  open: number;
  answered: number;
  closed: number;
  rejected: number;
  unresolved: number;
  total: number;
}
export interface PageMeta {
  count: number;
  truncated: boolean;
  pages: { index: number; width: number; height: number }[];
  source: { name: string; kind: string };
  version: { id: number; label: string };
}

// ---------------------------------------------------------------- P21：圖號申請與預約

export type SegmentType = "text" | "select" | "project" | "input" | "seq";
export interface RuleSegment {
  type: SegmentType;
  value?: string;
  label?: string;
  options?: { value: string; label: string }[];
  length?: number;
  pattern?: string;
  width?: number;
  start?: number;
}
export const SEGMENT_TYPES: Record<SegmentType, string> = {
  text: "固定文字",
  select: "下拉選單",
  project: "專案代碼",
  input: "申請人輸入",
  seq: "流水號",
};
export interface NumberRule {
  id: number;
  name: string;
  description: string;
  doc_types: DocType[];
  segments: RuleSegment[];
  is_active: boolean;
  sort: number;
  issued: number;
  has_seq: boolean;
  example: string;
  counters: { key: string; next: string; next_value: number }[];
}
export type NumberDisplayStatus = "reserved" | "expiring" | "expired" | "used" | "released" | "void";
export const NUMBER_STATUS: Record<NumberDisplayStatus, { label: string; color: string }> = {
  reserved: { label: "已預約", color: "blue" },
  expiring: { label: "即將到期", color: "gold" },
  expired: { label: "已過期", color: "red" },
  used: { label: "已使用", color: "green" },
  released: { label: "已釋出", color: "purple" },
  void: { label: "作廢", color: "default" },
};
export interface NumberItem {
  id: number;
  number: string;
  rule: { id: number; name: string } | null;
  seq: number | null;
  doc_type: DocType | null;
  title: string;
  project: { id: number; code: string; name: string } | null;
  deliverable_id: number | null;
  note: string;
  status: "reserved" | "used" | "released" | "void";
  display_status: NumberDisplayStatus;
  reserved_by: UserBrief;
  reserved_at: string;
  expires_at: string | null;
  extend_count: number;
  used_document: { id: number; doc_number: string; doc_type: DocType; title: string } | null;
  used_at: string | null;
  released_by: UserBrief | null;
  released_at: string | null;
  release_note: string;
  can_void: boolean;
  can_extend: boolean;
  can_admin: boolean;
}
export interface NumberingSettings {
  require_reservation: boolean;
  reserve_days: number;
  remind_days_before: number;
}
export interface NumberCheck {
  status: "empty" | "invalid" | "exists" | "mine" | "used" | "free" | "reserved_other" | "void" | "required";
  ok: boolean;
  message: string;
  base?: string;
  rule?: string | null;
}

// ---------------------------------------------------------------- P22：設計變更影響分析

interface ImpactSource {
  source_id: number;
  source_number: string;
  key: string;
}
export interface ImpactSuggestion {
  key: string;
  id: number;
  number: string;
  title: string;
  doc_type: DocType;
  state: DocState;
  released_revision: string | null;
  kind: "companion" | "parent";
  suggest: boolean;
  reason: string;
  source_ids: number[];
}
export interface ImpactParent extends ImpactSource {
  id: number;
  number: string;
  title: string;
  doc_type: DocType;
  state: DocState;
  released_revision: string | null;
  level: number;
  path: string[];
  quantity: number;
  unit: string;
  top: boolean;
  cycle: boolean;
}
export interface ImpactTransmittal extends ImpactSource {
  transmittal_id: number;
  number: string;
  recipient_name: string;
  purpose: TransmittalPurpose;
  purpose_label: string;
  status: TransmittalStatus;
  revision: string;
  reply_code: string;
  issued_on: string | null;
}
export interface ImpactDeliverable extends ImpactSource {
  id: number;
  project_id: number;
  project: string;
  milestone: string;
  title: string;
  due_date: string | null;
  waived: boolean;
}
export interface ImpactItem extends ImpactSource {
  id: number;
  number: string;
  name: string;
  status: string;
  status_label: string;
  released_revision: string;
  note: string;
}
export interface ImpactPart extends ImpactSource {
  id: number;
  part_number: string;
  name: string;
  role_label: string;
}
export interface ImpactStack extends ImpactSource {
  id: number;
  number: string;
  title: string;
  status: TsStatus;
  result: TsResult | "";
  role: "assembly" | "part";
  role_label: string;
  status_label: string;
  result_label: string;
}
export interface ImpactFmea extends ImpactSource {
  id: number;
  number: string;
  title: string;
  status: string;
  needs_review: boolean;
  role: "target" | "linked";
  role_label: string;
  status_label: string;
  h: number;
  open_h: number;
}
export interface ImpactRequirement extends ImpactSource {
  id: number;
  number: string;
  code: string;
  title: string;
  status: ReqStatus;
  status_label: string;
  priority_label: string;
  target_text: string;
  verify: ReqVerify;
  verify_label: string;
  via: string;
}
export interface ImpactWarning extends ImpactSource {
  kind: string;
  label: string;
  text: string;
  link: string;
}
export interface ImpactResult {
  generated_at: string;
  sources: BomDocBrief[];
  suggestions: ImpactSuggestion[];
  parents: ImpactParent[];
  transmittals: ImpactTransmittal[];
  deliverables: ImpactDeliverable[];
  items: ImpactItem[];
  parts: ImpactPart[];
  /** P38；較早凍結的清單沒有這一類 */
  stacks?: ImpactStack[];
  /** P40；較早凍結的清單沒有這一類 */
  fmeas?: ImpactFmea[];
  /** P42；較早凍結的清單沒有這一類 */
  requirements?: ImpactRequirement[];
  warnings: ImpactWarning[];
  summary: {
    documents: number;
    suggestions: number;
    parents: number;
    top_assemblies: number;
    recipients: number;
    transmittals: number;
    projects: number;
    warnings: number;
    stacks?: number;
    fmeas?: number;
    requirements?: number;
  };
}
export type ImpactCategory =
  | "suggestions"
  | "parents"
  | "transmittals"
  | "deliverables"
  | "items"
  | "parts"
  | "stacks"
  | "fmeas"
  | "requirements"
  | "warnings";
export type ImpactDiff = Record<ImpactCategory, { added: string[]; removed: { key: string }[] }> & { changed: boolean };
export interface ECRImpact {
  snapshot: ImpactResult | null;
  snapshot_at: string | null;
  live: ImpactResult;
  diff: ImpactDiff | null;
}
export interface ReissueRow {
  document_id: number;
  number: string;
  title: string;
  doc_type: DocType;
  old_revision: string;
  old_number: string;
  transmittal_id: number;
  transmittal_number: string;
  new_revision: string | null;
  ready: boolean;
  reissued: boolean;
}
export interface ReissueGroup {
  key: string;
  recipient_id: number | null;
  recipient_name: string;
  purpose: TransmittalPurpose;
  purpose_label: string;
  rows: ReissueRow[];
  reissued: { id: number; number: string; status: TransmittalStatus }[];
  ready: number;
  pending: number;
}

// ---------------------------------------------------------------- P23：圖面標題欄自動檢查

export type TitleblockStatus = "ok" | "mismatch" | "warning" | "no_text" | "unsupported" | "failed";
export const TITLEBLOCK_STATUS: Record<TitleblockStatus, { label: string; color: string }> = {
  ok: { label: "一致", color: "green" },
  mismatch: { label: "不一致", color: "red" },
  warning: { label: "需留意", color: "orange" },
  no_text: { label: "讀不到文字", color: "default" },
  unsupported: { label: "不支援", color: "default" },
  failed: { label: "檢查失敗", color: "default" },
};
export interface TitleblockSummary {
  status: TitleblockStatus;
  stale: boolean;
  ignored: boolean;
  errors: number;
  warnings: number;
  messages: string[];
  ignore_reason: string;
}
export interface TitleblockFinding {
  code: string;
  level: "error" | "warning" | "info";
  field: string;
  expected: string;
  found: string;
  page: number | null;
  message: string;
  basis: string;
}
export interface TitleblockInfo {
  applicable: boolean;
  enabled: boolean;
  block_submit: boolean;
  ai_ready: boolean;
  version_id: number | null;
  version_label: string;
  check: {
    id: number;
    status: TitleblockStatus;
    status_label: string;
    method: "text" | "text+ai";
    findings: TitleblockFinding[];
    ai_data: Record<string, string> | null;
    expected_number: string;
    expected_title: string;
    checked_at: string;
    stale: boolean;
    ignored: boolean;
    ignored_by: string | null;
    ignored_at: string | null;
    ignore_reason: string;
  } | null;
}
export interface TitleblockSettings {
  enabled: boolean;
  block_submit: boolean;
  use_ai: boolean;
  check_title: boolean;
  ai_ready: boolean;
}
export type TitleblockCounts = Record<TitleblockStatus, number> & { drawings: number; unchecked: number; ignored: number };

// ---------------------------------------------------------------- 發行核准章（P24）

export interface ApprovalRow {
  role: string;
  name: string;
  date: string;
  proxy: string | null;
}

export interface ApprovalSnapshot {
  kind: "review" | "direct";
  review: string | null;
  released_at: string;
  rows: ApprovalRow[];
}

export type StampCorner = "br" | "bl" | "tr" | "tl";

export interface ApprovalStampSettings {
  enabled: boolean;
  corner: StampCorner;
  offset_x_mm: number;
  offset_y_mm: number;
  width_mm: number;
  pages: "first" | "all";
  title: string;
  submitter_label: string;
  direct_release: boolean;
  avoid_content: boolean;
  qr: boolean;
  qr_public: boolean;
  qr_base_url?: string;
}

export const STAMP_CORNERS: Record<StampCorner, string> = { br: "右下", bl: "左下", tr: "右上", tl: "左上" };

// ---------------------------------------------------------------- 圖面 QR 碼查詢（P25）

export type QrVerdict = "latest" | "superseded" | "obsolete" | "unreleased";

export interface QrRev {
  revision: string;
  released_at: string | null;
  full_number: string;
}

export interface QrLookup {
  number: string;
  title: string;
  doc_type: DocType;
  scanned: QrRev;
  latest: QrRev | null;
  is_latest: boolean;
  state: string;
  verdict: QrVerdict;
  changes: { kind: "review" | "ecr" | "ecn"; label: string; number: string; title?: string; link?: string }[];
  logged_in: boolean;
  document_id?: number;
  version_id?: number;
  latest_version_id?: number | null;
  /** 是否顯示「回報圖面問題」（P26） */
  report_enabled?: boolean;
}

// ---------------------------------------------------------------- 現場回報（P26）

export type FieldReportStatus = "open" | "acknowledged" | "resolved" | "converted";
export const FIELD_REPORT_CATEGORIES: { value: string; label: string }[] = [
  { value: "dimension", label: "尺寸問題" },
  { value: "conflict", label: "干涉衝突" },
  { value: "unbuildable", label: "無法加工或組裝" },
  { value: "unclear", label: "圖面不清楚" },
  { value: "other", label: "其他" },
];
export const FIELD_REPORT_STATUS: Record<FieldReportStatus, { label: string; color: string }> = {
  open: { label: "待處理", color: "red" },
  acknowledged: { label: "處理中", color: "orange" },
  resolved: { label: "已結案", color: "green" },
  converted: { label: "已轉 ECR", color: "blue" },
};
export interface FieldReport {
  id: number;
  number: string;
  category: string;
  category_label: string;
  description: string;
  status: FieldReportStatus;
  status_label: string;
  document: { id: number; doc_number: string | null; title: string; doc_type: DocType };
  version: { id: number; revision: string; full_number: string; label: string };
  old_version: boolean;
  latest_revision: string | null;
  reporter: { name: string; company: string; contact: string; user: UserBrief | null; ip?: string };
  assignee: UserBrief | null;
  photo_count: number;
  machine?: { id: number; serial: string; customer: string } | null;
  machine_serial_text?: string;
  ecr: { id: number; number: string; status: ECRStatus } | null;
  resolution: string;
  resolved_by: UserBrief | null;
  resolved_at: string | null;
  first_response_at?: string | null;
  created_at: string;
  updated_at: string;
  photos?: { n: number; width: number; height: number; size: number }[];
  replies?: { id: number; user: UserBrief; body: string; public: boolean; created_at: string }[];
}
export interface FieldReportTrack {
  number: string;
  status: FieldReportStatus;
  status_label: string;
  category_label: string;
  description: string;
  document: { number: string; title: string; revision: string };
  created_at: string;
  photo_count: number;
  assignee: string | null;
  replies: { by: string; body: string; created_at: string }[];
  resolution: string;
  resolved_at: string | null;
  ecr_number: string | null;
}
export interface FieldReportSettings {
  enabled: boolean;
  public: boolean;
  group_id: number | null;
}

// ---------------------------------------------------------------- 定期複審（P27）

export type PeriodicReviewStatus = "none" | "ok" | "due_soon" | "overdue" | "revising";
export const PERIODIC_REVIEW_STATUS: Record<PeriodicReviewStatus, { label: string; color: string }> = {
  none: { label: "不需複審", color: "default" },
  ok: { label: "有效", color: "green" },
  due_soon: { label: "即將複審", color: "orange" },
  overdue: { label: "逾期未複審", color: "red" },
  revising: { label: "改版中", color: "blue" },
};
export const PERIODIC_REVIEW_TYPES = ["standard", "form", "catalog"] as const;
export interface PeriodicReviewInfo {
  status: PeriodicReviewStatus;
  status_label: string;
  due: string | null;
  days_left: number | null;
  owner: UserBrief;
  owner_custom: boolean;
  months: number;
  months_source: "custom" | "default";
  last_reviewed_at: string | null;
  last_result: "valid" | "revise" | null;
  enabled: boolean;
}
export interface PeriodicReviewRecord {
  id: number;
  result: "valid" | "revise";
  comment: string;
  user: UserBrief;
  revision: string | null;
  created_at: string;
}
export interface PeriodicReviewDetail {
  periodic_review: PeriodicReviewInfo | null;
  history: PeriodicReviewRecord[];
}
export interface PeriodicReviewDoc {
  id: number;
  doc_number: string;
  title: string;
  doc_type: DocType;
  state: DocState;
  revision: string;
  released_at: string | null;
  periodic_review: PeriodicReviewInfo;
}
export interface PeriodicReviewSettings {
  enabled: boolean;
  months: Record<(typeof PERIODIC_REVIEW_TYPES)[number], number>;
  remind_days: number;
}

// ---------------------------------------------------------------- P30：廠商送審
export type SubmittalStatus = "waiting" | "reviewing" | "revise" | "approved" | "cancelled";
export const SUBMITTAL_STATUS: Record<SubmittalStatus, { label: string; color: string }> = {
  waiting: { label: "等廠商送", color: "default" },
  reviewing: { label: "審查中", color: "blue" },
  revise: { label: "待廠商修正", color: "orange" },
  approved: { label: "結案", color: "green" },
  cancelled: { label: "作廢", color: "default" },
};
export const SUBMITTAL_CODES: Record<string, { label: string; color: string }> = {
  A: { label: "A 核可", color: "green" },
  B: { label: "B 依意見修改後核可", color: "gold" },
  C: { label: "C 退回修改", color: "red" },
  D: { label: "D 僅供參考", color: "default" },
};
export interface SubmittalBrief {
  id: number;
  number: string;
  title: string;
  project: { id: number; code: string; name: string } | null;
  recipient_id: number | null;
  vendor_name: string;
  vendor_contact: string;
  reviewer: { id: number; name: string } | null;
  status: SubmittalStatus;
  due_date: string | null;
  round_count: number;
  last_code: string;
  last_submitted_at: string | null;
  review_due: string | null;
  overdue: "" | "review" | "vendor";
  created_by: string;
  created_at: string;
  closed_at: string | null;
}
export interface SubmittalFileInfo {
  id: number;
  filename: string;
  size: number;
}
export interface SubmittalRoundInfo {
  id: number;
  seq: number;
  submitted_at: string;
  submitter_name: string;
  submitter_note: string;
  files: SubmittalFileInfo[];
  code: string;
  code_label: string;
  comment: string;
  decided_at: string | null;
  result_filename: string;
  review_due: string | null;
  decided_by?: string | null;
  comments?: { id: number; user: string; body: string; created_at: string }[];
}
export interface VendorLinkInfo {
  url: string;
  state: "none" | "active" | "expired";
  expires_at: string | null;
  sent_at: string | null;
  opened_at: string | null;
  recipient_email: string;
  can_email: boolean;
  smtp: boolean;
}
export interface Submittal extends SubmittalBrief {
  spec_ref: string;
  description: string;
  review_days: number;
  cancel_reason: string;
  co_reviewers: { id: number; name: string }[];
  rounds: SubmittalRoundInfo[];
  portal: VendorLinkInfo;
  can_decide: boolean;
  can_comment: boolean;
  activity: PortalActivity[];
}
export interface SubmittalList {
  items: SubmittalBrief[];
  total: number;
  counts: Record<SubmittalStatus, number>;
}
export interface SubmittalSettings {
  enabled: boolean;
  review_days: number;
  expire_days: number;
  auto_email: boolean;
}
export interface VendorSubmittalView {
  company: string;
  number: string;
  title: string;
  spec_ref: string;
  description: string;
  project: { code: string; name: string } | null;
  vendor_name: string;
  vendor_contact: string;
  status: SubmittalStatus;
  status_label: string;
  cancel_reason: string;
  due_date: string | null;
  expires_on: string | null;
  can_submit: boolean;
  rounds: SubmittalRoundInfo[];
  codes: Record<string, string>;
  max_files: number;
  max_file_mb: number;
}

// ---------------------------------------------------------------- P31：紙本圖發放、回收與借閱
export type PaperStatus = "active" | "recall" | "returned" | "destroyed" | "lost" | "cancelled";
export const PAPER_STATUS: Record<PaperStatus, { label: string; color: string }> = {
  active: { label: "使用中", color: "blue" },
  recall: { label: "待回收", color: "orange" },
  returned: { label: "已回收", color: "green" },
  destroyed: { label: "已銷毀", color: "green" },
  lost: { label: "遺失", color: "red" },
  cancelled: { label: "作廢", color: "default" },
};
export const PAPER_REASON: Record<string, string> = { superseded: "已有新版", obsolete: "文件作廢", transmittal_cancelled: "發圖單作廢" };
export const PAPER_KIND: Record<string, string> = { issued: "發出", master: "資料室正本" };
export interface PaperLoanInfo {
  id: number;
  borrower: string;
  borrower_user_id: number | null;
  borrowed_at: string;
  due_on: string;
  returned_at: string | null;
  received_by: string | null;
  note: string;
  overdue: boolean;
}
export interface PaperCopyBrief {
  id: number;
  number: string;
  document: { id: number; number: string; title: string; doc_type: string; state: DocState };
  revision: string;
  latest_revision: string;
  copies: number;
  holder_name: string;
  holder_user: { id: number; name: string } | null;
  recipient_id: number | null;
  location: string;
  kind: "issued" | "master";
  transmittal: { id: number; number: string } | null;
  status: PaperStatus;
  recall_reason: string;
  recalled_at: string | null;
  recall_due: string | null;
  returned_at: string | null;
  returned_by: string | null;
  return_note: string;
  note: string;
  responsible: { id: number; name: string } | null;
  created_by: string;
  created_at: string;
  loan: PaperLoanInfo | null;
  overdue: "" | "recall" | "loan";
}
export interface PaperCopy extends PaperCopyBrief {
  loans: PaperLoanInfo[];
}
export interface PaperCopyList {
  items: PaperCopyBrief[];
  total: number;
  counts: { recall: number; recall_overdue: number; active: number; master: number; lent: number; loan_overdue: number; closed: number; all: number };
  enabled: boolean;
  loan_days: number;
}
export interface PaperSettings {
  enabled: boolean;
  from_transmittals: boolean;
  recall_days: number;
  loan_days: number;
  include_reference: boolean;
}

// ---------------------------------------------------------------- P32：設計經驗庫與送審檢查表
export type LessonSeverity = "info" | "important" | "critical";
export const LESSON_SEVERITY: Record<LessonSeverity, { label: string; color: string }> = {
  info: { label: "參考", color: "default" },
  important: { label: "重要", color: "gold" },
  critical: { label: "必看", color: "red" },
};
export const LESSON_SOURCES: Record<string, string> = { manual: "手動", field_report: "現場回報", ecr: "ECR", submittal: "廠商送審", design_review: "設計審查", inspection: "首件檢驗" };
export interface Lesson {
  id: number;
  number: string;
  title: string;
  problem: string;
  cause: string;
  recommendation: string;
  severity: LessonSeverity;
  tags: string[];
  doc_types: string[];
  category: { id: number; name: string } | null;
  project: { id: number; code: string; name: string } | null;
  scope: string;
  status: "active" | "archived";
  source: { type: string; id: number | null; label: string; link: string };
  documents: { id: number; number: string; title: string }[];
  created_by: string;
  created_at: string;
  updated_at: string;
  can_edit: boolean;
  linked?: boolean;
}
export interface LessonDraft {
  title: string;
  problem: string;
  cause: string;
  recommendation: string;
  severity: LessonSeverity;
  tags: string[];
  doc_types: string[];
  project_id: number | null;
  category_id?: number | null;
  document_ids: number[];
  documents: { id: number; number: string; title: string }[];
  source_type: string;
  source_id: number | null;
  source_label: string;
}
export interface LessonList {
  items: Lesson[];
  total: number;
  counts: Record<LessonSeverity, number>;
}
export interface Checklist {
  id: number;
  name: string;
  description: string;
  doc_types: string[];
  category: { id: number; name: string } | null;
  project: { id: number; code: string; name: string } | null;
  scope: string;
  is_active: boolean;
  items: { id: number; text: string; hint: string; condition: ChecklistCondition; condition_label: string }[];
  created_by: string;
  updated_at: string;
}
export type ChecklistCondition = "" | "heat_treatment" | "surface_treatment" | "material" | "assembly" | "titleblock_issue";
export const CHECKLIST_CONDITIONS: Record<ChecklistCondition, string> = {
  "": "一律",
  heat_treatment: "料號有熱處理",
  surface_treatment: "料號有表面處理",
  material: "料號有材質",
  assembly: "文件有 BOM",
  titleblock_issue: "圖框檢查有問題",
};
export interface LessonSettings {
  enabled: boolean;
  enforce: boolean;
  lesson_min_severity: LessonSeverity;
  self_check: boolean;
}
export interface SubmitChecklist extends LessonSettings {
  checklists: { id: number; name: string; description: string; documents: string[]; items: { key: string; text: string; required: boolean }[] }[];
  lessons: {
    key: string;
    id: number;
    number: string;
    title: string;
    problem: string;
    recommendation: string;
    severity: LessonSeverity;
    required: boolean;
    documents: string[];
    linked: boolean;
  }[];
  required: number;
}
// 圖面發行前逐份自檢（P39）
export type ScResult = "" | "ok" | "na" | "fix";
export type ScState = "" | "todo" | "draft" | "done" | "rejected";
export const SC_RESULT: Record<Exclude<ScResult, "">, string> = { ok: "符合", na: "不適用", fix: "待修正" };
export const SC_STATE: Record<Exclude<ScState, "">, { label: string; color: string }> = {
  todo: { label: "未開始", color: "default" },
  draft: { label: "填寫中", color: "processing" },
  done: { label: "已完成", color: "success" },
  rejected: { label: "有打回", color: "error" },
};
export interface ScCounts {
  total: number;
  ok: number;
  na: number;
  fix: number;
  blank: number;
  rejected: number;
  rejected_open: number;
}
export interface ScItem {
  id: number;
  key: string;
  group: string;
  text: string;
  hint: string;
  data: string;
  result: ScResult;
  note: string;
  review_status: "" | "accepted" | "rejected";
  review_note: string;
  reviewed_by: { id: number; display_name: string } | null;
  reviewed_at: string | null;
  rejected_count: number;
}
export interface SelfCheck {
  id: number | null;
  document: { id: number; doc_number: string; full_number: string; title: string; doc_type: string; state: string };
  project: { id: number; code: string; name: string } | null;
  version: { id: number; label: string; revision: string } | null;
  latest_version?: { id: number; label: string } | null;
  status: "" | "draft" | "done";
  stale?: boolean;
  changed?: boolean;
  needs_sync: boolean;
  state: ScState;
  state_label: string;
  counts: ScCounts;
  completed_by: { id: number; display_name: string } | null;
  completed_at: string | null;
  review: { id: number; number: string; status: string } | null;
  updated_at: string | null;
  items?: ScItem[];
  can_edit?: boolean;
  can_reopen?: boolean;
  can_sync?: boolean;
}
export interface DocSelfCheckInfo {
  enabled: boolean;
  applicable: boolean;
  state: ScState;
  state_label: string;
  preview: { key: string; group: string; text: string; hint: string; data: string }[];
  self_check: SelfCheck | null;
  can_start: boolean;
}
export interface ScPrecheck {
  enabled: boolean;
  enforce: boolean;
  missing: number;
  items: {
    document_id: number;
    full_number: string;
    title: string;
    state: ScState;
    state_label: string;
    complete: boolean;
    needs_sync: boolean;
    self_check_id: number | null;
    counts: ScCounts | null;
  }[];
}
export interface ScReviewCard {
  enabled: boolean;
  can_review: boolean;
  items: (ScPrecheck["items"][number] & { self_check: SelfCheck | null })[];
}
export interface ScStat {
  checklist_item_id: number | null;
  group: string;
  text: string;
  used: number;
  ok: number;
  na: number;
  fix: number;
  rejected: number;
  rejected_sheets: number;
  reject_rate: number;
  na_rate: number;
}
export interface ReviewChecklist {
  confirmed_at: string;
  by: string;
  enforce: boolean;
  missing: number;
  items: {
    key: string;
    kind: "check" | "lesson";
    group: string;
    text: string;
    recommendation?: string;
    severity?: LessonSeverity;
    required: boolean;
    checked: boolean;
    documents: string[];
    lesson_id?: number;
    number?: string;
  }[];
}

// ---------------------------------------------------------------- 材料主檔與 BOM 重量成本（P33）

export interface Material {
  id: number;
  code: string;
  name: string;
  category: string;
  density: number;
  standard: string;
  price_per_kg: number | null;
  note: string;
  is_active: boolean;
  used: number;
  yield_strength: number | null;
  tensile_strength: number | null;
  elastic_modulus: number | null;
  shear_modulus: number | null;
}
export type ProcessKind = "heat" | "surface";
export const PROCESS_KINDS: Record<ProcessKind, string> = { heat: "熱處理", surface: "表面處理" };
export interface ProcessOption {
  id: number;
  kind: ProcessKind;
  name: string;
  price_per_kg: number | null;
  note: string;
  is_active: boolean;
  sort: number;
  used: number;
}
export type RollupSource = "item" | "part" | "sum" | "manual" | "estimate";
export const ROLLUP_SOURCES: Record<RollupSource, string> = { item: "料號", part: "外購件", sum: "子件加總", manual: "手填", estimate: "估算" };
export interface RollupInfo {
  category: "make" | "buy" | null;
  material: string;
  heat_treatment: string;
  surface_treatment: string;
  unit_weight: number | null;
  total_weight: number | null;
  weight_source: RollupSource | null;
  weight_partial: boolean;
  measured_weight: number | null;
  unit_cost: number | null;
  total_cost: number | null;
  cost_source: RollupSource | null;
  cost_partial: boolean;
  cost_note: string;
}
export interface RollupNode extends BomNode {
  rollup: RollupInfo;
  children: RollupNode[];
}
export interface RollupMissing {
  path: string;
  number: string;
  name: string;
  total_quantity: number;
  reason: string;
}
export interface BomRollup {
  document: BomDocBrief;
  version_id: number;
  number: string;
  revision: string;
  released: boolean;
  unresolved: number;
  lines: RollupNode[];
  total_weight: number;
  total_cost: number;
  currency: string;
  measured_weight: number | null;
  weight_complete: boolean;
  cost_complete: boolean;
  categories: Record<"make" | "buy", { weight: number; cost: number; count: number }>;
  materials: { material: string; weight: number; count: number; share: number }[];
  missing_weight: RollupMissing[];
  missing_cost: RollupMissing[];
  foreign: { currency: string; amount: number }[];
}

// ---------------------------------------------------------------- P34 設計計算書

export type CalcKind = "strength" | "bearing" | "motor" | "bolt" | "spring" | "seal" | "fit" | "other";
export const CALC_KINDS: Record<CalcKind, string> = {
  strength: "強度",
  bearing: "軸承壽命",
  motor: "馬達選型",
  bolt: "螺栓",
  spring: "彈簧",
  seal: "密封",
  fit: "配合",
  other: "其他",
};
export type CalcCriterion = "" | ">=" | "<=";

export interface CalcResult {
  name: string;
  value: number | null;
  unit: string;
  criterion: CalcCriterion;
  limit: number | null;
  ok?: boolean | null;
}

export interface CalcSheet {
  document_id: number;
  kind: CalcKind;
  kind_label: string;
  summary: string;
  results: CalcResult[];
  ng_count: number;
  min_safety: number | null;
  updated_by: string | null;
  updated_at: string | null;
  exists: boolean;
}

export type CalcStatus = "valid" | "pending" | "unreleased";
export const CALC_STATUS: Record<CalcStatus, { label: string; color: string }> = {
  valid: { label: "有效", color: "green" },
  pending: { label: "待確認", color: "orange" },
  unreleased: { label: "計算書未發行", color: "default" },
};

export interface CalcDocBrief {
  id: number;
  full_number: string;
  title: string;
  doc_type: DocType;
  state: DocState;
  revision: string;
}

export interface CalcLink {
  id: number;
  calc: CalcDocBrief;
  target: CalcDocBrief;
  note: string;
  checked_revision: string | null;
  checked_calc_revision: string | null;
  checked_by: string | null;
  checked_at: string | null;
  created_by: string | null;
  status: CalcStatus;
  status_label: string;
  sheet?: CalcSheet;
}

export type CalcOnSubmit = "off" | "warn" | "block";
export interface CalcSettings {
  enabled: boolean;
  on_submit: CalcOnSubmit;
  notify_on_release: boolean;
}

export interface CalcRow extends CalcDocBrief {
  kind: CalcKind;
  kind_label: string;
  summary: string;
  ng_count: number;
  min_safety: number | null;
  results: CalcResult[];
  released_revision: string | null;
  link_count: number;
  pending_count: number;
  targets: string[];
  owner: string | null;
}

export interface CalcPrecheck {
  enabled: boolean;
  on_submit: CalcOnSubmit;
  blocked: boolean;
  pending: {
    link_id: number;
    document_id: number;
    full_number: string;
    calc: CalcDocBrief;
    status: CalcStatus;
    status_label: string;
    checked_revision: string | null;
  }[];
  ng: { document_id: number; full_number: string; title: string; items: string[] }[];
}

// ---------------------------------------------------------------- P35 BOM 版次比較

export type BomChange = "added" | "removed" | "qty" | "revision" | "unit" | "meta";
export const BOM_CHANGE: Record<BomChange, { label: string; color: string }> = {
  added: { label: "新增", color: "green" },
  removed: { label: "刪除", color: "red" },
  qty: { label: "數量", color: "orange" },
  revision: { label: "換版", color: "blue" },
  unit: { label: "單位", color: "purple" },
  meta: { label: "項次／備註", color: "default" },
};

export interface BomCompareSide {
  quantity: number;
  total_quantity: number;
  unit: string;
  revision: string | null;
  find_no: string;
  note: string;
}

export interface BomCompareRow {
  key: string;
  level: number;
  kind: "document" | "part" | "unresolved";
  document_id: number | null;
  part_id: number | null;
  number: string;
  name: string;
  status: "added" | "removed" | "changed" | "same";
  changes: BomChange[];
  left: BomCompareSide | null;
  right: BomCompareSide | null;
  delta: number | null;
  inner_changes: boolean;
  children: BomCompareRow[];
}

export interface BomCompareHeader {
  document_id: number;
  version_id: number;
  number: string;
  title: string;
  revision: string;
  label: string;
  released: boolean;
  released_at: string | null;
  has_bom: boolean;
}

export type BomCompareSummary = Record<BomChange, number> & { changed_rows: number };

export interface BomCompareResult {
  left: BomCompareHeader;
  right: BomCompareHeader;
  same_document: boolean;
  mode: "tree" | "flat";
  levels: number;
  details: boolean;
  rows: BomCompareRow[];
  summary: BomCompareSummary;
}

export interface EcnBomDiff {
  executed: boolean;
  items: {
    document_id: number;
    number: string;
    title: string;
    from_revision: string;
    left: BomCompareHeader;
    right: BomCompareHeader;
    summary: BomCompareSummary;
    rows: BomCompareRow[];
    flat_summary: BomCompareSummary;
    flat_rows: BomCompareRow[];
  }[];
}

// ---------------------------------------------------------------- P36 設計審查

export type DrStage = "dr0" | "dr1" | "dr2" | "dr3" | "other";
export const DR_STAGES: Record<DrStage, string> = {
  dr0: "DR0 構想審查",
  dr1: "DR1 基本設計審查",
  dr2: "DR2 細部設計審查",
  dr3: "DR3 試作檢討",
  other: "其他",
};
export type DrStatus = "planned" | "held" | "closed";
export const DR_STATUS: Record<DrStatus, { label: string; color: string }> = {
  planned: { label: "預定", color: "default" },
  held: { label: "已開會", color: "blue" },
  closed: { label: "已結案", color: "green" },
};
export type DrConclusion = "" | "pass" | "conditional" | "fail";
export const DR_CONCLUSION: Record<Exclude<DrConclusion, "">, { label: string; color: string }> = {
  pass: { label: "通過", color: "green" },
  conditional: { label: "有條件通過", color: "orange" },
  fail: { label: "不通過", color: "red" },
};
export type DrActionStatus = "open" | "done" | "cancelled";
export const DR_ACTION_STATUS: Record<DrActionStatus, { label: string; color: string }> = {
  open: { label: "未結案", color: "orange" },
  done: { label: "已完成", color: "green" },
  cancelled: { label: "已取消", color: "default" },
};
export type DrSeverity = "normal" | "important";
export const DR_SEVERITY: Record<DrSeverity, string> = { normal: "一般", important: "重要" };

export interface DrUser {
  id: number;
  display_name: string;
}
export interface DrDoc {
  id: number;
  full_number: string;
  doc_number: string;
  title: string;
  revision: string;
  doc_type: DocType;
  state: DocState;
}
export interface DrAction {
  id: number;
  review_id: number;
  review_number: string;
  review_title: string;
  review_stage: DrStage;
  review_status: DrStatus;
  project: { id: number; code: string; name: string } | null;
  seq: number;
  label: string;
  title: string;
  detail: string;
  owner: DrUser | null;
  due_date: string | null;
  severity: DrSeverity;
  document: DrDoc | null;
  status: DrActionStatus;
  resolution: string;
  closed_by: DrUser | null;
  closed_at: string | null;
  overdue_days: number;
  can_close?: boolean;
  can_edit?: boolean;
}
export interface DesignReview {
  id: number;
  number: string;
  project: { id: number; code: string; name: string } | null;
  stage: DrStage;
  title: string;
  held_on: string | null;
  location: string;
  chair: DrUser | null;
  status: DrStatus;
  conclusion: DrConclusion;
  action_count: number;
  open_actions: number;
  overdue_actions: number;
  created_by: DrUser | null;
  created_at: string;
  can_manage?: boolean;
  reviewed_revision?: string | null;
}
export interface DesignReviewDetail extends DesignReview {
  external_attendees: string;
  minutes: string;
  attendees: DrUser[];
  documents: (DrDoc & { reviewed_revision: string; revised: boolean })[];
  actions: DrAction[];
  ai_prep: DrAiPrep | null;
}

// P91 設計審查 AI 助理
export type DrAiKind = "prep" | "minutes" | "gate";
export const DR_AI_TOPIC: Record<string, string> = {
  spec: "功能與規格",
  strength: "強度與計算",
  accuracy: "精度與剛性",
  thermal: "潤滑與熱",
  manufacture: "製造與組裝",
  quality: "品質與檢驗",
  cost: "成本",
  other: "其他",
};
export const GATE_AI_LEVEL: Record<string, { label: string; color: string }> = {
  ready: { label: "可以過關", color: "green" },
  conditional: { label: "建議有條件通過", color: "orange" },
  not_ready: { label: "尚未準備好", color: "red" },
};
export interface DrAiPrep {
  text: string;
  focus: { topic: string; text: string; refs: EcrRef[] }[];
  questions: { text: string; refs: EcrRef[]; asked: boolean }[];
  by: string;
  at: string;
  review_id: number;
}
export interface GateAiCheck {
  level: string;
  text: string;
  gaps: { text: string; refs: EcrRef[] }[];
  conditions: string[];
  by: string;
  at: string;
  review_id: number;
}
export interface DrAiReview {
  id: number;
  kind: DrAiKind;
  target_type: "dr" | "gate";
  target_id: number;
  gate_key: string;
  status: "draft" | "applied" | "dismissed";
  data: {
    summary?: string;
    focus?: { topic: string; text: string; refs: number[] }[];
    questions?: { text: string; refs: number[] }[];
    conclusion?: string;
    decision?: string;
    actions?: { title: string; detail: string; owner: string; due_days: number; severity: "normal" | "important"; doc: string }[];
    level?: string;
    gaps?: { text: string; refs: number[] }[];
    conditions?: string[];
  };
  sources: CamReviewSource[];
  candidates: { users?: { u: string; id: number; name: string }[]; docs?: { d: string; id: number; number: string; title: string }[] };
  provider: string;
  model: string;
  applied: Record<string, unknown> | null;
  created_by: string;
  created_at: string | null;
}
export interface DrAiRun {
  review: DrAiReview | null;
  manual: ManualPayload | null;
}
export type DrOnSubmit = "off" | "warn" | "block";
export interface DrSettings {
  enabled: boolean;
  on_submit: DrOnSubmit;
  remind_days: number;
}
export interface DrPrecheck {
  enabled: boolean;
  on_submit: DrOnSubmit;
  blocked: boolean;
  items: (DrAction & { for_document: { id: number; full_number: string } })[];
}
export interface DocDesignReviews {
  reviews: DesignReview[];
  actions: DrAction[];
  open: number;
  config: DrSettings;
}

// ---------------------------------------------------------------- P37 首件檢驗

export type QcKind = "first_article" | "prototype" | "incoming";
export const QC_KINDS: Record<QcKind, string> = { first_article: "首件檢驗", prototype: "試作檢驗", incoming: "進料抽驗" };
export type QcResult = "pass" | "conditional" | "fail";
export const QC_RESULT: Record<QcResult, { label: string; color: string }> = {
  pass: { label: "合格", color: "green" },
  conditional: { label: "特採", color: "orange" },
  fail: { label: "不合格", color: "red" },
};
export type QcStatus = "draft" | "completed";
export const QC_STATUS: Record<QcStatus, { label: string; color: string }> = {
  draft: { label: "檢驗中", color: "blue" },
  completed: { label: "已完成", color: "default" },
};
export type QcMark = "ok" | "ng" | "pending";
export type QcItemType = "variable" | "attribute";

export interface QcItem {
  id?: number;
  seq?: number;
  balloon: string;
  characteristic: string;
  item_type: QcItemType;
  nominal: number | null;
  upper_tol: number | null;
  lower_tol: number | null;
  unit: string;
  instrument: string;
  gauge_id?: number | null;
  note: string;
  values: (number | string | null)[];
  min?: number | null;
  max?: number | null;
  marks?: QcMark[];
  judge?: QcMark;
  /** P81：發行中管制計畫標記的特殊特性 */
  special?: SpecialMark;
}
export interface QcSummary {
  ok: number;
  ng: number;
  pending: number;
  total: number;
  suggested: "" | "pass" | "fail";
}
export interface Inspection {
  id: number;
  number: string;
  document: { id: number; doc_number: string | null; title: string; doc_type: DocType; full_number: string; current_revision: string };
  project: { id: number; code: string; name: string } | null;
  version_id: number;
  revision: string;
  version_number: string;
  version_released: boolean;
  kind: QcKind;
  supplier: string;
  lot_no: string;
  quantity: number | null;
  sample_size: number;
  inspected_on: string | null;
  inspector: { id: number; display_name: string } | null;
  status: QcStatus;
  result: "" | QcResult;
  disposition: string;
  note: string;
  ecr: { id: number; number: string } | null;
  created_by: { id: number; display_name: string } | null;
  completed_by: { id: number; display_name: string } | null;
  completed_at: string | null;
  created_at: string;
  summary: QcSummary;
  items?: QcItem[];
  can_edit?: boolean;
  can_reopen?: boolean;
}
export interface QcPending {
  document_id: number;
  doc_number: string | null;
  title: string;
  doc_type: DocType;
  full_number: string;
  revision: string;
  released_at: string;
  released_by: string | null;
  project: { id: number; code: string } | null;
  draft: { id: number; number: string } | null;
}
export interface QcSupplierRow {
  supplier: string;
  total: number;
  pass: number;
  conditional: number;
  fail: number;
  pass_rate: number | null;
}
export interface DocInspectionsData {
  items: Inspection[];
  applicable: boolean;
  released_revision: string | null;
  first_article_done: boolean;
  latest_result: "" | QcResult;
}

/** 判定（與後端相同規則）：計量落在 公稱+下公差～公稱+上公差 為 OK；計數 ok／ng。 */
export function qcLimits(it: Pick<QcItem, "nominal" | "upper_tol" | "lower_tol">): [number | null, number | null] {
  if (it.nominal === null || it.nominal === undefined || Number.isNaN(it.nominal)) return [null, null];
  return [it.nominal + (it.lower_tol ?? 0), it.nominal + (it.upper_tol ?? 0)];
}
export function qcJudgeValue(it: Pick<QcItem, "item_type" | "nominal" | "upper_tol" | "lower_tol">, v: number | string | null | undefined): QcMark {
  if (v === null || v === undefined || v === "") return "pending";
  if (it.item_type === "attribute") return v === "ok" ? "ok" : v === "ng" ? "ng" : "pending";
  const [lo, hi] = qcLimits(it);
  const n = typeof v === "number" ? v : Number(v);
  if (lo === null || hi === null || Number.isNaN(n)) return "pending";
  const tol = 1e-9 * Math.max(1, Math.abs(hi), Math.abs(lo));
  return n >= lo - tol && n <= hi + tol ? "ok" : "ng";
}
export function qcJudgeItem(marks: QcMark[]): QcMark {
  return marks.includes("ng") ? "ng" : marks.includes("pending") ? "pending" : "ok";
}

// ---------------------------------------------------------------- P38 公差疊加分析

export type TsStatus = "draft" | "confirmed";
export const TS_STATUS: Record<TsStatus, { label: string; color: string }> = {
  draft: { label: "編輯中", color: "blue" },
  confirmed: { label: "已確認", color: "default" },
};
export type TsResult = "pass" | "statistical" | "fail";
export const TS_RESULT: Record<TsResult, { label: string; color: string }> = {
  pass: { label: "合格", color: "green" },
  statistical: { label: "統計合格", color: "orange" },
  fail: { label: "不合格", color: "red" },
};
export interface TsDocBrief {
  id: number;
  doc_number: string;
  title: string;
  doc_type: DocType;
  full_number: string;
  released_revision: string | null;
}
export interface TsContribution {
  wc_pct: number;
  rss_pct: number;
}
export interface TsItem {
  id?: number;
  seq?: number;
  label: string;
  balloon: string;
  direction: 1 | -1;
  nominal: number | null;
  upper_tol: number;
  lower_tol: number;
  note: string;
  document: TsDocBrief | null;
  confirmed_revision?: string | null;
  max?: number | null;
  min?: number | null;
  contribution?: TsContribution | null;
  /** P96 */
  kind?: TsKind;
  gdt_type?: string;
  gdt_value?: number | null;
  general_class?: string;
  gdt_symbol?: string;
  gdt_note?: string;
  dist?: TsDist;
  cpk?: number;
  mean_shift?: number;
  spc_id?: number | null;
  adjust?: boolean;
  cost_grade?: 1 | 2 | 3;
  alpha?: number | null;
  stat?: TsStat | null;
  spc?: TsSpc | null;
}
export type TsKind = "dim" | "gdt" | "general";
export type TsDist = "normal" | "uniform" | "triangular" | "skew";
export const TS_KINDS: Record<TsKind, string> = { dim: "尺寸", gdt: "幾何公差", general: "一般公差" };
export const TS_DISTS: Record<TsDist, string> = { normal: "常態", uniform: "均勻", triangular: "三角", skew: "偏斜" };
export const TS_GENERAL: Record<string, string> = { f: "精級 f", m: "中級 m", c: "粗級 c", v: "極粗級 v" };
export interface TsStat {
  mean: number;
  sigma: number;
  source: "normal" | "uniform" | "triangular" | "skew" | "spc";
}
export interface TsSpc {
  number: string;
  name: string;
  enough: boolean;
  count?: number;
  mean?: number;
  std?: number;
  cpk?: number | null;
  low?: boolean;
}
export interface TsGdtType {
  value: string;
  label: string;
  symbol: string;
  note: string;
}
export interface TsTemplate {
  code: string;
  name: string;
  description: string;
  items: { label: string; direction: 1 | -1; kind: TsKind; gdt_type: string; adjust: boolean }[];
}
export interface TsMc {
  runs: number;
  seed: number;
  mean: number;
  std: number;
  min: number;
  max: number;
  q_low: number;
  q_high: number;
  ppm_low: number;
  ppm_high: number;
  ppm: number;
  cpk: number | null;
  histogram: { counts: number[]; edges: number[] };
  hot?: { mean: number; std: number; ppm: number; ppm_low: number; ppm_high: number; cpk: number | null; q_low: number; q_high: number };
  at: string;
  outdated: boolean;
}
export interface TsAllocItem {
  index: number;
  label: string;
  nominal: number;
  current_half: number;
  suggested_half: number;
  it_grade: number | null;
  cost_grade: number;
  contribution_pct: number | null;
  action: "tighten" | "loosen" | "keep";
}
export interface TsAllocation {
  error?: string;
  method: "wc" | "rss";
  half_req: number;
  offset: number;
  usable_half: number;
  fixed_half: number;
  k: number;
  items: TsAllocItem[];
  priority: number[];
  advice: string[];
  result: TsResult | "";
}
export interface TsShim {
  error?: string;
  index: number;
  label: string;
  direction: 1 | -1;
  rest_min: number;
  rest_max: number;
  step: number;
  max_step: number;
  count: number;
  classes: { from: number; to: number; thickness: number }[];
  warning?: string;
}
export interface TsAnalysis {
  allocation: TsAllocation;
  shim: TsShim | null;
}
export interface TsCalc {
  count: number;
  missing: number;
  nominal: number | null;
  wc: { min: number; max: number; tol: number } | null;
  rss: { mean: number; min: number; max: number; tol: number; sigma: number } | null;
  yield_pct: number | null;
  result: TsResult | "";
  contributions?: (TsContribution | null)[];
  stats?: (TsStat | null)[];
}
export interface TsChange {
  document_id: number;
  doc_number: string;
  title: string;
  from: string | null;
  to: string | null;
  text: string;
}
export interface ToleranceStack {
  id: number;
  number: string;
  title: string;
  document: TsDocBrief;
  project: { id: number; code: string; name: string } | null;
  description: string;
  req_lower: number | null;
  req_upper: number | null;
  unit: string;
  status: TsStatus;
  result: TsResult | "";
  confirmed_by: { id: number; display_name: string } | null;
  confirmed_at: string | null;
  confirmed_revision: string | null;
  created_by: { id: number; display_name: string } | null;
  created_at: string;
  updated_at: string | null;
  item_count: number;
  calc: TsCalc;
  stale: boolean;
  changes: TsChange[];
  items?: TsItem[];
  can_edit?: boolean;
  can_reopen?: boolean;
  can_delete?: boolean;
  role?: "assembly" | "part";
  /** P96 */
  calc_hot?: TsCalc | null;
  template?: string;
  template_name?: string;
  delta_t?: number | null;
  mc_runs?: number;
  mc_seed?: number;
  mc?: TsMc | null;
  shim_step?: number | null;
  calc_document?: TsDocBrief | null;
}
export interface TsDim {
  balloon: string;
  label: string;
  nominal: number;
  upper_tol: number;
  lower_tol: number;
  unit: string;
  source: string;
}
export interface DocToleranceStacksData {
  items: ToleranceStack[];
  stale: number;
  applicable: boolean;
}

function tsErf(x: number): number {
  // Abramowitz–Stegun 7.1.26，誤差 < 1.5e-7
  const sign = x < 0 ? -1 : 1;
  const t = 1 / (1 + 0.3275911 * Math.abs(x));
  const y = 1 - ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x);
  return sign * y;
}
const tsPhi = (z: number) => 0.5 * (1 + tsErf(z / Math.SQRT2));

function tsWithin(lo: number, hi: number, rl: number | null, ru: number | null) {
  const tol = 1e-9 * Math.max(1, Math.abs(lo), Math.abs(hi));
  return (rl === null || lo >= rl - tol) && (ru === null || hi <= ru + tol);
}

/** 與後端相同的計算，供編輯時即時顯示；儲存後以後端結果為準。 */
export function tsCalc(
  items: Pick<TsItem, "direction" | "nominal" | "upper_tol" | "lower_tol">[],
  reqLower: number | null,
  reqUpper: number | null,
): TsCalc {
  const parts = items.map((it) => {
    if (it.nominal === null || it.nominal === undefined || Number.isNaN(it.nominal)) return null;
    const up = it.upper_tol || 0;
    const lo = it.lower_tol || 0;
    const d = it.direction === -1 ? -1 : 1;
    const hiV = it.nominal + up;
    const loV = it.nominal + lo;
    return {
      max: d === 1 ? hiV : -loV,
      min: d === 1 ? loV : -hiV,
      nominal: d * it.nominal,
      mid: d * (it.nominal + (up + lo) / 2),
      half: (up - lo) / 2,
    };
  });
  const ok = parts.filter((p): p is NonNullable<typeof p> => p !== null);
  const missing = parts.length - ok.length;
  if (!ok.length)
    return { count: parts.length, missing, nominal: null, wc: null, rss: null, yield_pct: null, result: "", contributions: parts.map(() => null) };
  const sum = (f: (p: (typeof ok)[number]) => number) => ok.reduce((a, p) => a + f(p), 0);
  const sumT = sum((p) => p.half);
  const sumT2 = sum((p) => p.half * p.half);
  const mean = sum((p) => p.mid);
  const rss = Math.sqrt(sumT2);
  const wc = { min: sum((p) => p.min), max: sum((p) => p.max), tol: sumT };
  const round2 = (v: number) => Math.round(v * 100) / 100;
  const contributions = parts.map((p) =>
    p === null ? null : { wc_pct: sumT ? round2((p.half / sumT) * 100) : 0, rss_pct: sumT2 ? round2(((p.half * p.half) / sumT2) * 100) : 0 },
  );
  // 還有項目沒填公稱值時不判定
  const hasReq = (reqLower !== null || reqUpper !== null) && missing === 0;
  let yieldPct: number | null = null;
  let result: TsResult | "" = "";
  if (hasReq) {
    const sigma = rss / 3;
    if (sigma <= 1e-9) yieldPct = tsWithin(mean, mean, reqLower, reqUpper) ? 100 : 0;
    else {
      const hi = reqUpper !== null ? tsPhi((reqUpper - mean) / sigma) : 1;
      const lo = reqLower !== null ? tsPhi((reqLower - mean) / sigma) : 0;
      yieldPct = Math.max(0, hi - lo) * 100;
    }
    result = tsWithin(wc.min, wc.max, reqLower, reqUpper) ? "pass" : tsWithin(mean - rss, mean + rss, reqLower, reqUpper) ? "statistical" : "fail";
  }
  return {
    count: parts.length,
    missing,
    nominal: sum((p) => p.nominal),
    wc,
    rss: { mean, min: mean - rss, max: mean + rss, tol: rss, sigma: rss / 3 },
    yield_pct: yieldPct,
    result,
    contributions,
  };
}

/** 公差分析的數字顯示：最多 4 位小數，去掉多餘的 0。 */
export function tsFmt(v: number | null | undefined, digits = 4): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const s = v.toFixed(digits).replace(/\.?0+$/, "");
  return s === "-0" ? "0" : s;
}

// DFMEA 設計失效模式與影響分析（P40）
export type FmeaAp = "" | "H" | "M" | "L";
export type FmeaActionStatus = "" | "open" | "done" | "cancelled";
export const FMEA_AP: Record<Exclude<FmeaAp, "">, { label: string; color: string; bg: string }> = {
  H: { label: "高", color: "#cf1322", bg: "#fff1f0" },
  M: { label: "中", color: "#d46b08", bg: "#fff7e6" },
  L: { label: "低", color: "#389e0d", bg: "#f6ffed" },
};
export const FMEA_STATUS: Record<string, { label: string; color: string }> = {
  draft: { label: "編輯中", color: "default" },
  active: { label: "已確認", color: "success" },
};
export const FMEA_ACTION_STATUS: Record<Exclude<FmeaActionStatus, "">, { label: string; color: string }> = {
  open: { label: "進行中", color: "processing" },
  done: { label: "已完成", color: "success" },
  cancelled: { label: "不採取", color: "default" },
};
// AIAG-VDA 2019 DFMEA 行動優先度對照表（與後端 app/services/fmea.py 相同）：[S 下限, [[O 下限, D 7-10/5-6/2-4/1]]]
const FMEA_AP_TABLE: [number, [number, string][]][] = [
  [9, [[8, "HHHH"], [6, "HHHH"], [4, "HHHM"], [2, "HMLL"], [1, "LLLL"]]],
  [7, [[8, "HHHH"], [6, "HHHM"], [4, "HMMM"], [2, "MMLL"], [1, "LLLL"]]],
  [4, [[8, "HHMM"], [6, "MMML"], [4, "MLLL"], [2, "LLLL"], [1, "LLLL"]]],
  [2, [[8, "MMLL"], [6, "LLLL"], [4, "LLLL"], [2, "LLLL"], [1, "LLLL"]]],
  [1, [[1, "LLLL"]]],
];
export function fmeaAP(s?: number | null, o?: number | null, d?: number | null): FmeaAp {
  if (!s || !o || !d) return "";
  for (const [sMin, rows] of FMEA_AP_TABLE) {
    if (s < sMin) continue;
    for (const [oMin, cols] of rows) {
      if (o >= oMin) return cols[d >= 7 ? 0 : d >= 5 ? 1 : d >= 2 ? 2 : 3] as FmeaAp;
    }
  }
  return "L";
}
export interface FmeaUser {
  id: number;
  display_name: string;
}
export interface FmeaRow {
  id?: number;
  sort?: number;
  item: string;
  failure_mode: string;
  effect: string;
  severity: number | null;
  cause: string;
  prevention: string;
  occurrence: number | null;
  detection_ctrl: string;
  detection: number | null;
  ap?: FmeaAp;
  rpn?: number | null;
  action: string;
  owner: FmeaUser | null;
  due_date: string | null;
  action_status: FmeaActionStatus;
  action_taken?: string;
  completed_at?: string | null;
  new_severity?: number | null;
  new_occurrence?: number | null;
  new_detection?: number | null;
  new_ap?: FmeaAp;
  new_rpn?: number | null;
  overdue_days?: number;
  has_action?: boolean;
  document: { id: number; full_number: string; title: string } | null;
  lesson?: { id: number; number: string; title: string } | null;
  inspection?: { id: number; number: string } | null;
  can_act?: boolean;
}
export interface FmeaCounts {
  rows: number;
  H: number;
  M: number;
  L: number;
  blank: number;
  open_h: number;
  h_no_action: number;
  actions_open: number;
  actions_done: number;
  overdue: number;
}
export interface Fmea {
  id: number;
  number: string;
  title: string;
  scope: string;
  team: string;
  document: { id: number; doc_number: string; full_number: string; title: string; doc_type: string };
  project: { id: number; code: string; name: string } | null;
  version: { id: number; label: string; revision: string } | null;
  latest_version: { id: number; label: string } | null;
  status: "draft" | "active";
  needs_review: boolean;
  confirmed_by: FmeaUser | null;
  confirmed_at: string | null;
  created_by: FmeaUser;
  created_at: string;
  updated_at: string | null;
  counts: FmeaCounts;
  rows?: FmeaRow[];
  role?: "target" | "linked";
  can_edit?: boolean;
  can_confirm?: boolean;
  can_reopen?: boolean;
  can_delete?: boolean;
  can_copy?: boolean;
}
export interface FmeaAction extends FmeaRow {
  fmea: { id: number; number: string; title: string; status: string };
  for_document: { id: number; full_number: string; title: string };
  project: { id: number; code: string } | null;
}
export interface FmeaSettings {
  require_action: boolean;
  submit_check: boolean;
  criteria: Record<"S" | "O" | "D", string[]>;
}
export interface FmeaStats {
  fmeas: number;
  before: Record<"H" | "M" | "L", number>;
  after: Record<"H" | "M" | "L", number>;
  actions: { total: number; open: number; done: number; cancelled: number; overdue: number; completion_rate: number };
  projects: { project: { id: number; code: string; name: string } | null; fmeas: number; rows: number; H: number; open_h: number; actions_open: number }[];
  causes: { cause: string; count: number }[];
}
export interface FmeaPrecheck {
  enabled: boolean;
  blocked: boolean;
  items: { id: number; number: string; title: string; document_id: number; full_number: string; missing: number; rows: string[] }[];
}

// ---------------------------------------------------------------- P41 標準件與共用件

export type Preference = "normal" | "preferred" | "restricted";
export const PREFERENCE: Record<Preference, { label: string; color: string }> = {
  normal: { label: "一般", color: "default" },
  preferred: { label: "優選", color: "green" },
  restricted: { label: "限用", color: "red" },
};
export interface ReuseAlt {
  kind: "item" | "part";
  id: number;
  number: string;
  name: string;
  document_id: number | null;
  link: string;
}
export interface ReuseMark {
  preference?: Preference;
  preference_note?: string;
  alt_number?: string;
  alt?: ReuseAlt | null;
}
export interface ReuseCandidate extends ReuseMark {
  kind: "item" | "part";
  id: number;
  number: string;
  name: string;
  spec: string;
  material: string;
  category: string;
  manufacturer: string;
  preference: Preference;
  status: string;
  document_id: number | null;
  version_id: number | null;
  has_thumbnail: boolean;
  link: string;
  uses: number;
  projects: number;
  quantity: number;
  score?: number;
  rank?: number;
  reasons?: string[];
}
export interface ReuseRecommendIn {
  kind?: "any" | "item" | "part";
  name?: string;
  spec?: string;
  material?: string;
  part_class_id?: number | null;
  specs?: Record<string, unknown>;
  exclude_kind?: "" | "item" | "part";
  exclude_id?: number | null;
  limit?: number;
  family_id?: number | null;
  params?: Record<string, unknown>;
}
export interface ReuseBrief {
  kind: "item" | "part";
  id: number;
  number: string;
  name: string;
  preference: Preference;
  link: string;
}
export interface ReusePair {
  kind: "item" | "part";
  key: string;
  a: ReuseCandidate;
  b: ReuseCandidate;
  score: number;
  reasons: string[];
  suggest_keep: "a" | "b";
}
export interface ReuseDecision {
  id: number;
  kind: "item" | "part";
  a: ReuseBrief | null;
  b: ReuseBrief | null;
  status: "merged" | "dismissed";
  keep: ReuseBrief | null;
  note: string;
  decided_by: { id: number; display_name: string };
  decided_at: string;
}
export const REUSE_PAIR_STATUS: Record<"merged" | "dismissed", { label: string; color: string }> = {
  merged: { label: "已合併", color: "blue" },
  dismissed: { label: "不是重複", color: "default" },
};
export interface ReuseSummary {
  total: number;
  shared: number;
  single: number;
  unused: number;
  shared_rate: number | null;
  single_rate: number | null;
}
export interface ReuseRestrictedBom {
  document_id: number;
  number: string;
  title: string;
  state: DocState;
  project: string;
  lines: { number: string; name: string; alt_number: string }[];
}
export interface ReuseStats {
  items: ReuseSummary;
  parts: ReuseSummary;
  preferred_count: number;
  restricted_count: number;
  bom_lines: number;
  preferred_lines: number;
  preferred_rate: number | null;
  restricted_lines: number;
  restricted_boms: ReuseRestrictedBom[];
  top: { kind: "item" | "part"; number: string; name: string; preference: Preference; uses: number; projects: number; quantity: number; link: string }[];
  projects: {
    project_id: number;
    code: string;
    name: string;
    child_count: number;
    shared: number;
    shared_rate: number | null;
    lines: number;
    preferred_rate: number | null;
    restricted: number;
  }[];
  pending_duplicates: { item: number; part: number };
}
export type ReuseCheckMode = "off" | "warn" | "block";
export const REUSE_CHECK_MODE: Record<ReuseCheckMode, string> = { off: "不檢查", warn: "提示", block: "擋下（不能送審）" };
export interface ReuseSettings {
  restricted_check: ReuseCheckMode;
  min_score: number;
  dup_score: number;
}
export interface ReusePrecheck {
  mode: ReuseCheckMode;
  enabled: boolean;
  blocked: boolean;
  items: { document_id: number; full_number: string; title: string; lines: { number: string; name: string; note: string; alt_number: string; reason?: "restricted" | "eol" | "obsolete" }[] }[];
}

// 設計規格書與需求追溯（P42）
export type ReqStatus = "draft" | "active" | "cancelled";
export type ReqPriority = "must" | "should" | "nice";
export type ReqCriterion = ">=" | "<=" | "range" | "=" | "text";
export type ReqVerify = "verified" | "verifying" | "unverified" | "failed";
export type ReqTargetType = "document" | "calc" | "stack" | "fmea" | "inspection";
export type ReqLinkStatus = "ok" | "ng" | "pending" | "realized" | "designing" | "missing";
export const REQ_STATUS: Record<ReqStatus, { label: string; color: string }> = {
  draft: { label: "草稿", color: "default" },
  active: { label: "已核定", color: "blue" },
  cancelled: { label: "取消", color: "default" },
};
export const REQ_PRIORITY: Record<ReqPriority, { label: string; color: string }> = {
  must: { label: "必須", color: "volcano" },
  should: { label: "應該", color: "gold" },
  nice: { label: "希望", color: "default" },
};
export const REQ_CRITERION: Record<ReqCriterion, string> = { ">=": "≥ 以上", "<=": "≤ 以下", range: "範圍", "=": "= 等於", text: "文字敘述" };
/** 驗證狀態：顏色之外一律附文字與圖示 */
export const REQ_VERIFY: Record<ReqVerify, { label: string; color: string; fill: string }> = {
  verified: { label: "已驗證", color: "green", fill: "#389e0d" },
  verifying: { label: "驗證中", color: "blue", fill: "#1677ff" },
  unverified: { label: "未驗證", color: "default", fill: "#bfbfbf" },
  failed: { label: "不符合", color: "red", fill: "#cf1322" },
};
export const REQ_LINK_STATUS: Record<ReqLinkStatus, { label: string; color: string }> = {
  ok: { label: "已驗證", color: "green" },
  ng: { label: "不符合", color: "red" },
  pending: { label: "驗證中", color: "blue" },
  realized: { label: "已實現", color: "green" },
  designing: { label: "設計中", color: "default" },
  missing: { label: "目標已刪除", color: "default" },
};
export const REQ_TARGET: Record<ReqTargetType, string> = {
  document: "實現文件",
  calc: "計算書",
  stack: "公差分析",
  fmea: "DFMEA",
  inspection: "檢驗",
};
export interface ReqUser {
  id: number;
  display_name: string;
}
export interface RequirementLink {
  id: number;
  target_type: ReqTargetType;
  type_label: string;
  kind: "realize" | "verify";
  target_id: number;
  result_name: string;
  note: string;
  label: string;
  title: string;
  link: string;
  missing: boolean;
  status: ReqLinkStatus;
  status_label: string;
  summary: string;
  stale: boolean;
  confirmed_revision: number;
  confirmed_by: ReqUser | null;
  confirmed_at: string | null;
}
export interface RequirementHistory {
  revision: number;
  at: string;
  by: string;
  note: string;
  changes: { field: string; label: string; before: string | null; after: string | null }[];
}
export interface Requirement {
  id: number;
  number: string;
  code: string;
  title: string;
  description: string;
  category: string;
  priority: ReqPriority;
  priority_label: string;
  criterion: ReqCriterion;
  target: number | null;
  lower: number | null;
  upper: number | null;
  unit: string;
  target_text: string;
  source: string;
  source_document: { id: number; full_number: string; title: string } | null;
  project: { id: number; code: string; name: string };
  owner: ReqUser | null;
  status: ReqStatus;
  status_label: string;
  revision: number;
  cancel_reason: string;
  approved_by: ReqUser | null;
  approved_at: string | null;
  created_by: ReqUser;
  created_at: string;
  updated_at: string | null;
  verify: ReqVerify;
  verify_label: string;
  verify_links: number;
  ok: number;
  ng: number;
  pending: number;
  stale: number;
  realize_links: number;
  realized: number;
  links?: RequirementLink[];
  history?: RequirementHistory[];
  can_edit?: boolean;
  can_approve?: boolean;
  can_cancel?: boolean;
  can_reopen?: boolean;
  can_delete?: boolean;
  via?: string[];
}
export interface ReqMatrixCell {
  id: number;
  label: string;
  title: string;
  link: string;
  status: ReqLinkStatus;
  status_label: string;
  summary: string;
  stale: boolean;
  result_name: string;
  missing: boolean;
}
export interface ReqMatrixRow {
  id: number;
  number: string;
  code: string;
  title: string;
  category: string;
  priority: ReqPriority;
  priority_label: string;
  status: ReqStatus;
  target_text: string;
  revision: number;
  cells: Record<ReqTargetType, ReqMatrixCell[]>;
  verify: ReqVerify;
  verify_label: string;
  stale: number;
  realize_links: number;
}
export interface ReqMatrix {
  columns: { key: ReqTargetType; label: string }[];
  rows: ReqMatrixRow[];
}
export interface ReqStatBucket {
  total: number;
  verified: number;
  verifying: number;
  unverified: number;
  failed: number;
  stale: number;
  no_realization: number;
  rate: number;
}
export interface ReqStats {
  total: ReqStatBucket;
  projects: (ReqStatBucket & { project: { id: number; code: string; name: string } })[];
  categories: (ReqStatBucket & { category: string })[];
  priorities: (ReqStatBucket & { priority: ReqPriority; label: string })[];
  must_open: { id: number; number: string; code: string; title: string; verify: ReqVerify; verify_label: string; project_code: string }[];
  must_open_count: number;
}
export interface ReqSettings {
  categories: string[];
  require_owner: boolean;
}
export interface ReqTarget {
  id: number;
  label: string;
  title: string;
  status_label: string;
  results?: { name: string; value: number | null; unit: string; ok: boolean | null }[];
}
export type ReqImportAction = "create" | "update" | "unchanged" | "locked" | "error";
export interface ReqImportRow {
  row: number;
  code: string;
  title: string;
  action: ReqImportAction;
  errors: string[];
  changes: string[];
  number?: string;
  target_text?: string;
}
export interface ReqImport {
  rows: ReqImportRow[];
  counts: Record<ReqImportAction, number>;
  committed?: { created: number; updated: number };
}

// ---------------------------------------------------------------- 設計工時（P43）
export interface TsRef {
  id: number;
  code: string;
  name: string;
}
export interface TsEntry {
  id: number;
  user: { id: number; display_name: string };
  work_date: string;
  project: TsRef;
  activity: string;
  hours: number;
  document: { id: number; full_number: string; title: string; doc_type: DocType } | null;
  deliverable: { id: number; title: string; milestone: string } | null;
  task: { id: number; title: string } | null;
  change_notice: { id: number; number: string; title: string } | null;
  note: string;
  can_edit?: boolean;
}
export interface TsSettings {
  activities: string[];
  daily_max: number;
  lock_days: number;
  default_rate: number | null;
  remind_below: number;
}
export interface TsSuggestion {
  project: TsRef;
  activity: string;
  document: TsEntry["document"];
  task: TsEntry["task"];
  deliverable: TsEntry["deliverable"];
  change_notice: TsEntry["change_notice"];
  last_week_hours: number;
}
export interface TsWeek {
  user: { id: number; display_name: string };
  start: string;
  days: { date: string; hours: number; over: boolean; locked: boolean; future: boolean }[];
  total: number;
  entries: TsEntry[];
  suggestions: TsSuggestion[];
  config: Pick<TsSettings, "activities" | "daily_max" | "lock_days">;
}
export interface TsBucket {
  hours: number;
}
export interface TsProjectSummary {
  project: TsRef;
  total_hours: number;
  budget_hours: number | null;
  usage: number | null;
  change_hours: number;
  entries: number;
  people: number;
  milestones: { id: number | null; name: string; budget_hours: number | null; hours: number; usage: number | null; cost?: number }[];
  activities: (TsBucket & { activity: string })[];
  users: (TsBucket & { user_id: number; display_name: string; rate?: number | null; cost?: number | null })[];
  documents: (TsBucket & { document_id: number; full_number: string; title: string; doc_type: DocType; released: boolean })[];
  is_admin: boolean;
  cost?: number;
  hours_without_rate?: number;
}
export interface TsStats {
  start: string;
  end: string;
  total_hours: number;
  change_hours: number;
  people: number;
  projects: { project: TsRef; hours: number; total_hours: number; budget_hours: number | null; usage: number | null }[];
  activities: (TsBucket & { activity: string })[];
  per_type: { doc_type: DocType; label: string; documents: number; average: number; median: number; max: number }[];
  top_documents: (TsBucket & { document_id: number; full_number: string; title: string; doc_type: DocType })[];
  ecns: (TsBucket & { id: number; number: string; title: string })[];
}
export interface TsMissing {
  week_start: string;
  week_end: string;
  threshold: number;
  items: { user_id: number; display_name: string; hours: number }[];
}
export interface TsTeam {
  weeks: string[];
  rows: { user_id: number; display_name: string; hours: number[]; total: number }[];
  missing: TsMissing;
}
export interface TsHours {
  total_hours: number;
  users: (TsBucket & { user_id: number; display_name: string })[];
  activities: (TsBucket & { activity: string })[];
}
export interface TsRate {
  user_id: number;
  username: string;
  display_name: string;
  hourly_rate: number | null;
  effective_rate: number | null;
}

// ---------------------------------------------------------------- ECN 生效點與庫存處置（P44）
export type EffectivityKind = "immediate" | "use_up" | "date" | "serial" | "next_order";
export type DispLocation = "stock" | "wip" | "vendor" | "shipped";
export type DispAction = "use_as_is" | "rework" | "scrap" | "return" | "retrofit";
export interface Disposition {
  id: number;
  location: DispLocation;
  location_label: string;
  action: DispAction;
  action_label: string;
  qty: number;
  unit_cost: number | null;
  extra_cost: number | null;
  cost: number;
  owner: { id: number; display_name: string } | null;
  due_date: string | null;
  done_at: string | null;
  done_by: { id: number; display_name: string } | null;
  overdue_days: number;
  note: string;
}
export interface DispTotals {
  scrap_qty: number;
  scrap_cost: number;
  rework_cost: number;
  cost: number;
  rows: number;
  open: number;
  missing_cost: number;
}
export interface EcnEffItem {
  id: number;
  document: { id: number; full_number: string; title: string; doc_type: DocType };
  from_revision: string;
  to_revision: string | null;
  effectivity: EffectivityKind;
  effectivity_label: string;
  effectivity_text: string;
  effective_date: string | null;
  effective_serial: string;
  effectivity_note: string;
  effective_at: string | null;
  effectivity_set: boolean;
  default_unit_cost: number | null;
  dispositions: Disposition[];
  totals: DispTotals;
}
export interface EcnEffectivity {
  ecn: { id: number; number: string; title: string; status: ECNStatus; executed_at: string | null; disposition_done_at: string | null };
  items: EcnEffItem[];
  totals: DispTotals;
  can_edit: boolean;
  options: {
    effectivity: { value: EffectivityKind; label: string }[];
    locations: { value: DispLocation; label: string; actions: DispAction[] }[];
    actions: { value: DispAction; label: string }[];
  };
}
export type DispositionRow = Disposition & {
  ecn: { id: number; number: string; title: string };
  document: { id: number; full_number: string; title: string };
};
export interface DispositionReport {
  start: string;
  end: string;
  months: { month: string; scrap_cost: number; rework_cost: number; scrap_qty: number }[];
  by_action: { action: DispAction; label: string; qty: number; cost: number }[];
  top: ({ id: number; number: string; title: string; executed_on: string } & DispTotals)[];
  totals: { scrap_cost: number; rework_cost: number; scrap_qty: number; ecns: number };
  open: DispositionRow[];
  overdue: number;
  upcoming: { ecn: { id: number; number: string; title: string }; document: string; effective_date: string; days: number }[];
  effective_unacked: { id: number; number: string; title: string }[];
}
export interface EcnEffSettings {
  require_before_execute: boolean;
  remind_overdue: boolean;
}

// ---------------------------------------------------------------- P45 機台序號履歷

export type MachineStatus = "building" | "shipped" | "retired";
export type RetrofitStatus = "pending" | "done" | "not_needed";
export type MachineCategory = "old" | "mismatch" | "unknown" | "retrofitted";
export interface Machine {
  id: number;
  serial: string;
  model: { id: number; full_number: string; doc_number: string | null; title: string };
  project: { id: number; code: string; name: string } | null;
  customer: string;
  order_no: string;
  /** P109：連到的訂單 */
  order_id: number | null;
  site: string;
  status: MachineStatus;
  status_label: string;
  built_on: string | null;
  shipped_on: string | null;
  config_frozen_at: string | null;
  config_as_of: string | null;
  config_revision: string | null;
  note: string;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  line_count: number;
  lag_lines: number;
  pending_retrofits: number;
  mismatch: number;
  options: number[];
  options_snapshot: OptionSnapshot[];
  options_text: string;
  options_label: string;
  doc_lang: DocLang;
  doc_bilingual: boolean;
}
export interface MachineLine {
  id: number;
  seq: number;
  level: number;
  path: string;
  find_no: string;
  kind: "document" | "part" | "unresolved";
  document_id: number | null;
  part_id: number | null;
  number: string;
  name: string;
  revision: string | null;
  original_revision: string | null;
  quantity: number;
  total_quantity: number;
  unit: string;
  replaced_by_ecn: { id: number; number: string } | null;
  current_revision: string | null;
  lag: number;
  lag_ecns: { id: number; number: string; title: string; to_revision: string | null }[];
}
export interface Retrofit {
  id: number;
  status: RetrofitStatus;
  status_label: string;
  note: string;
  done_at: string | null;
  done_by: string | null;
  created_at: string | null;
}
export interface MachineEcnRow {
  ecn: { id: number; number: string; title: string; executed_at: string | null };
  item_id: number;
  document: { id: number; full_number: string; title: string };
  revision: string | null;
  to_revision: string | null;
  effectivity_text: string;
  category: MachineCategory;
  category_label: string;
  retrofit: Retrofit | null;
}
export interface MachineDetail extends Machine {
  lines: MachineLine[];
  ecns: MachineEcnRow[];
  field_reports: {
    id: number;
    number: string;
    status: FieldReportStatus;
    category: string;
    description: string;
    created_at: string | null;
    document: { id: number; doc_number: string | null; title: string };
  }[];
  can_edit: boolean;
  can_refreeze: boolean;
}
export interface MachineList {
  items: Machine[];
  options: {
    models: { id: number; full_number: string; title: string }[];
    customers: string[];
    statuses: { value: MachineStatus; label: string }[];
  };
}
export interface MachineBrief {
  id: number;
  serial: string;
  customer: string;
  status: MachineStatus;
  status_label: string;
  shipped_on: string | null;
  built_on: string | null;
}
export interface MachineUsing extends MachineBrief {
  revisions: string[];
  quantity: number;
  replaced_by_ecn_id: number | null;
  model: { id: number; doc_number: string | null; title: string } | null;
}
export interface EcnMachineRow {
  machine: MachineBrief;
  revision: string | null;
  category: MachineCategory;
  category_label: string;
  retrofit: Retrofit | null;
}
export interface EcnMachines {
  executed: boolean;
  total: number;
  mismatch: number;
  pending: number;
  items: {
    id: number;
    document: { id: number; full_number: string; title: string };
    from_revision: string;
    to_revision: string | null;
    effectivity: EffectivityKind;
    effective_serial: string;
    effective_date: string | null;
    rows: EcnMachineRow[];
    counts: Record<MachineCategory, number>;
    shipped_qty: number | null;
    warning: string | null;
    retrofit: { total: number; done: number; pending: number; not_needed: number };
  }[];
}
export interface MachineImportRow {
  row: number;
  serial: string;
  model: string;
  action: "create" | "update" | "error";
  status: string | null;
  errors: string[];
  freeze?: boolean;
  options?: string | null;
}
export interface MachineImport {
  rows: MachineImportRow[];
  counts: Record<"create" | "update" | "error", number>;
  committed?: { created: number; updated: number; frozen: number };
}
export interface MachineSettings {
  remind: boolean;
  retrofit_days: number;
}
export const MACHINE_STATUS_COLOR: Record<MachineStatus, string> = { building: "blue", shipped: "green", retired: "default" };
export const MACHINE_CATEGORY_COLOR: Record<MachineCategory, string> = {
  old: "gold",
  mismatch: "red",
  unknown: "default",
  retrofitted: "green",
};


// 外購件停產與替代料（P46）
export type Lifecycle = "active" | "nrnd" | "eol" | "obsolete";
export type Compatibility = "drop_in" | "form_fit" | "verify";
export type EolCaseStatus = "open" | "in_progress" | "closed";
export type EolDecision = "replace" | "last_buy" | "redesign" | "keep";
export const LIFECYCLE: Record<Lifecycle, { label: string; color: string }> = {
  active: { label: "量產中", color: "green" },
  nrnd: { label: "不建議新設計", color: "gold" },
  eol: { label: "即將停產", color: "orange" },
  obsolete: { label: "已停產", color: "red" },
};
export const COMPATIBILITY: Record<Compatibility, string> = { drop_in: "直接替換", form_fit: "需改圖", verify: "需驗證" };
export const EOL_CASE_STATUS: Record<EolCaseStatus, { label: string; color: string }> = {
  open: { label: "待處理", color: "orange" },
  in_progress: { label: "處理中", color: "blue" },
  closed: { label: "已結案", color: "default" },
};
export const EOL_DECISION: Record<EolDecision, string> = {
  replace: "改用替代料",
  last_buy: "一次買足",
  redesign: "重新設計",
  keep: "庫存足夠不處理",
};
export interface EolPartBrief {
  id: number;
  part_number: string;
  name: string;
  manufacturer: string;
  model_no: string;
  lifecycle: Lifecycle;
  lifecycle_label: string;
  last_buy_date: string | null;
  obsolete_date: string | null;
  status: PartStatus;
}
export interface EolAlternate {
  id: number;
  part: EolPartBrief;
  compatibility: Compatibility;
  compatibility_label: string;
  note: string;
  verified: boolean;
  verified_at: string | null;
  verified_by: UserBrief | null;
  created_by: UserBrief | null;
  created_at: string;
  warning: string;
}
export interface EolCounts {
  assemblies: number;
  tops: number;
  projects: number;
  machines: number;
  machine_quantity: number;
  building: number;
  spare_models?: number;
  spare_quantity?: number;
}
export interface EolImpact {
  assemblies: { id: number; number: string; base_number: string; title: string; state: DocState; revision: string; quantity: number; unit: string }[];
  tops: { id: number; number: string; base_number: string; title: string; state: DocState; revision: string }[];
  projects: { id: number; code: string; name: string }[];
  machines: (MachineBrief & { quantity: number; revisions: string[]; model: { id: number; doc_number: string; title: string } | null })[];
  building: { id: number; serial: string; customer: string }[];
  spare_models?: SpareModel[];
  counts: EolCounts;
}
export interface PartLifecycleInfo {
  lifecycle: Lifecycle;
  lifecycle_label: string;
  eol_notice_date: string | null;
  last_buy_date: string | null;
  obsolete_date: string | null;
  lifecycle_source: string;
  lifecycle_note: string;
  lifecycle_updated_at: string | null;
  days_left: number | null;
}
export interface EolCase {
  id: number;
  number: string;
  part: EolPartBrief;
  status: EolCaseStatus;
  status_label: string;
  decision: EolDecision | "";
  decision_label: string;
  alt_part: EolPartBrief | null;
  last_buy_qty: number | null;
  owner: UserBrief | null;
  due_date: string | null;
  days_left: number | null;
  note: string;
  closed_at: string | null;
  closed_by: UserBrief | null;
  created_by: UserBrief | null;
  created_at: string;
  updated_at: string;
  ecns: { id: number; number: string; title: string; status: string; executed: boolean }[];
  part_restored: boolean;
  counts: EolCounts;
  impact?: EolImpact;
  lifecycle?: PartLifecycleInfo;
  alternates?: EolAlternate[];
  suggest?: string;
}
export interface PartEolDetail extends PartLifecycleInfo {
  part: EolPartBrief;
  alternates: EolAlternate[];
  alternate_of: EolAlternate[];
  suggest: string;
  impact: EolImpact;
  cases: EolCase[];
  open_case_id: number | null;
  created_case_id?: number | null;
}
export interface EolOverview {
  lifecycle: { key: Lifecycle; label: string; count: number }[];
  cases: { key: EolCaseStatus; label: string; count: number }[];
  open_cases: number;
  due_30: number;
  overdue: number;
  countdown: EolCase[];
  top: (EolPartBrief & EolCounts & { suggest: string })[];
  today: string;
}
export interface EolSettings {
  remind: boolean;
  remind_days: number[];
}

// ---------------------------------------------------------------- 機台備品清單（P47）

export type SpareCategory = "wear" | "critical" | "consumable";
export type SpareQtyMode = "fixed" | "ratio";
export const SPARE_CATEGORY: Record<SpareCategory, { label: string; color: string }> = {
  wear: { label: "易損件", color: "orange" },
  critical: { label: "關鍵備品", color: "red" },
  consumable: { label: "消耗品", color: "blue" },
};
export const SPARE_QTY_MODE: Record<SpareQtyMode, string> = { fixed: "每台固定", ratio: "裝用量 × 比例" };
export type SpareQuoteStatus = "draft" | "sent" | "ordered" | "cancelled";
export const SPARE_QUOTE_STATUS: Record<SpareQuoteStatus, { label: string; color: string }> = {
  draft: { label: "草稿", color: "default" },
  sent: { label: "已報價", color: "blue" },
  ordered: { label: "已下單", color: "green" },
  cancelled: { label: "取消", color: "red" },
};
export interface SpareDef {
  id: number;
  model_document_id: number;
  kind: "document" | "part";
  target_id: number;
  number: string;
  name: string;
  link: string;
  lifecycle?: Lifecycle;
  category: SpareCategory;
  category_label: string;
  qty_mode: SpareQtyMode;
  qty_value: number;
  rule_text: string;
  interval_months: number | null;
  note: string;
  created_by: UserBrief | null;
}
export interface SpareCandidate {
  kind: "document" | "part";
  id: number;
  number: string;
  name: string;
  quantity: number;
  unit: string;
  has_bom: boolean;
  defined: boolean;
  suggested: boolean;
  default_category: SpareCategory;
}
export interface SpareModel {
  id: number;
  number: string;
  title: string;
  category?: SpareCategory;
  category_label: string;
  rule_text: string;
}
export interface SpareLine {
  def_id?: number;
  kind: "document" | "part";
  id: number;
  number: string;
  base_number?: string;
  name: string;
  revision: string;
  latest_revision?: string | null;
  lag: boolean;
  pending_ecns?: string[];
  category: SpareCategory;
  category_label: string;
  rule_text?: string;
  interval_months?: number | null;
  installed?: number;
  quantity: number;
  unit: string;
  unit_price: number | null;
  lead_time_days: number | null;
  amount: number | null;
  lifecycle: Lifecycle | "";
  suggest: string;
  warnings: string[];
  note?: string;
  link: string;
  machines?: string[];
}
export interface MachineSpares {
  machine: MachineBrief & { model: { id: number; doc_number: string; title: string } };
  lines: SpareLine[];
  unused: (SpareDef & { reason: string })[];
  defined: number;
  total: number;
  missing_price: number;
  warnings: number;
}
export interface SparePreview {
  machines: { id: number; serial: string; customer: string }[];
  customer: string;
  lines: SpareLine[];
  total: number;
}
export interface SpareQuoteLine {
  id: number;
  seq: number;
  kind: "document" | "part" | "manual";
  document_id: number | null;
  part_id: number | null;
  number: string;
  name: string;
  revision: string;
  category: SpareCategory | "";
  category_label: string;
  quantity: number;
  unit: string;
  unit_price: number | null;
  lead_time_days: number | null;
  lifecycle: string;
  machines: string;
  note: string;
  amount: number | null;
  link: string | null;
}
export interface SpareQuote {
  id: number;
  number: string;
  customer: string;
  status: SpareQuoteStatus;
  status_label: string;
  currency: string;
  valid_until: string | null;
  note: string;
  machines: { id: number; serial: string }[];
  machine_serials: string[];
  line_count: number;
  total: number;
  missing_price: number;
  sent_at: string | null;
  ordered_at: string | null;
  created_at: string;
  updated_at: string;
  created_by: UserBrief | null;
  lines?: SpareQuoteLine[];
  warnings?: { number: string; name: string; message: string }[];
}

// ---------------------------------------------------------------- 機種選配 BOM（P48）

export type OptionMode = "single" | "multi";
export type OptionRuleKind = "requires" | "excludes";
export const OPTION_MODE: Record<OptionMode, string> = { single: "單選", multi: "複選" };
export const OPTION_RULE: Record<OptionRuleKind, string> = { requires: "需要", excludes: "不能同時選" };
export interface OptionSnapshot {
  value_id: number;
  group_code: string;
  group_name: string;
  code: string;
  name: string;
}
export interface OptionItem {
  id: number;
  kind: "document" | "part";
  target_id: number;
  number: string;
  name: string;
  quantity_override: number | null;
  link: string;
}
export interface OptionRule {
  id: number;
  kind: OptionRuleKind;
  kind_label: string;
  target_value_id: number;
  target: string;
  note: string;
}
export interface OptionValue {
  id: number;
  code: string;
  name: string;
  is_default: boolean;
  note: string;
  items: OptionItem[];
  rules: OptionRule[];
  usage: { shipped: number; building: number; total: number };
}
export interface OptionGroup {
  id: number;
  code: string;
  name: string;
  mode: OptionMode;
  mode_label: string;
  required: boolean;
  note: string;
  seq: number;
  values: OptionValue[];
}
export interface ModelOptions {
  model: { id: number; doc_number: string; title: string };
  groups: OptionGroup[];
  defaults: number[];
  checks: { level: "error" | "warning" | "info"; message: string }[];
  machines: number;
  machines_without_options: number;
}
export interface OptionCandidate {
  kind: "document" | "part";
  id: number;
  number: string;
  name: string;
  level: number;
  path: string;
  quantity: number;
  unit: string;
  has_bom: boolean;
  mapped: string[];
}
export interface OptionPreviewLine {
  path: string;
  level: number;
  kind: string;
  number: string;
  name: string;
  revision: string | null;
  quantity: number;
  total_quantity: number;
  unit: string;
  option: boolean;
  status: "kept" | "removed" | "changed";
  configured_quantity: number | null;
  configured_total: number | null;
}
export interface OptionPreview {
  values: number[];
  snapshot: OptionSnapshot[];
  text: string;
  errors: string[];
  number: string;
  lines: OptionPreviewLine[];
  counts: { total: number; kept: number; removed: number; changed: number };
}

/** 依群組與規則檢查配置（和後端 model_options.validate 一致）。 */
export function validateOptions(groups: OptionGroup[], ids: number[]): string[] {
  const vals = new Map<number, { v: OptionValue; g: OptionGroup }>();
  groups.forEach((g) => g.values.forEach((v) => vals.set(v.id, { v, g })));
  const chosen = new Set(ids.filter((i) => vals.has(i)));
  const label = (id: number) => {
    const x = vals.get(id);
    return x ? `${x.g.name}：${x.v.name}` : "";
  };
  const errors: string[] = [];
  if (ids.some((i) => !vals.has(i))) errors.push("有選項不屬於這個機種");
  for (const g of groups) {
    const picked = g.values.filter((v) => chosen.has(v.id));
    if (g.required && !picked.length) errors.push(`「${g.name}」必須選一個`);
    if (g.mode === "single" && picked.length > 1) errors.push(`「${g.name}」只能選一個（選了 ${picked.map((v) => v.name).join("、")}）`);
  }
  for (const i of Array.from(chosen).sort((a, b) => a - b)) {
    const v = vals.get(i)!.v;
    for (const r of v.rules) {
      const note = r.note ? `（${r.note}）` : "";
      if (r.kind === "requires" && !chosen.has(r.target_value_id)) errors.push(`選了「${label(i)}」需要「${label(r.target_value_id)}」${note}`);
      if (r.kind === "excludes" && chosen.has(r.target_value_id)) errors.push(`「${label(i)}」和「${label(r.target_value_id)}」不能同時選${note}`);
    }
  }
  return errors;
}


// ---------------------------------------------------------------- P49 相似零件搜尋

export type FamilyFieldType = "number" | "select" | "text";
export const FAMILY_FIELD_TYPES: Record<FamilyFieldType, string> = { number: "數字", select: "選單", text: "文字" };
export interface FamilyField {
  key: string;
  label: string;
  unit: string;
  type: FamilyFieldType;
  required: boolean;
  bbox: 0 | 1 | 2 | null;
  options?: string[];
}
export interface FamilyBrief {
  id: number;
  code: string;
  name: string;
  active: boolean;
}
export interface ItemFamily extends FamilyBrief {
  description: string;
  keywords: string;
  fields: FamilyField[];
  seq: number;
  item_count: number;
  complete_count: number;
}
export interface FamilyOverview {
  families: ItemFamily[];
  items: number;
  classified: number;
  unclassified: number;
}
export interface ParamsSuggest {
  family: FamilyBrief | null;
  dims: number[] | null;
  params: Record<string, number>;
  hint: string | null;
}
export interface UnclassifiedItem {
  id: number;
  number: string;
  name: string;
  spec: string;
  material: string;
  document_id: number | null;
  version_id: number | null;
  has_thumbnail: boolean;
  dims: number[] | null;
  suggested_family: FamilyBrief | null;
  suggested_params: Record<string, number>;
}
export interface ParamDeviation {
  key: string;
  label: string;
  value: number;
  limit: number;
  diff: number;
  pct: number;
  text: string;
}
export interface ParamSearchRow extends ReuseCandidate {
  surface_treatment: string;
  family: FamilyBrief | null;
  params: Record<string, string | number>;
  params_text: string;
  params_label: string;
  params_missing: string[];
  deviations: ParamDeviation[];
}
export interface ParamSearchResult {
  family: ItemFamily;
  matches: ParamSearchRow[];
  near: ParamSearchRow[];
  searched: number;
  near_pct: number;
}
export interface GeometryCoverage {
  total: number;
  with_signature: number;
  missing_stl: number;
  missing_other: number;
}
export interface GeometryHit {
  document_id: number;
  number: string;
  title: string;
  state: DocState;
  released: boolean;
  version_id: number;
  has_thumbnail: boolean;
  score: number;
  dims: number[];
  item:
    | (ReuseMark & {
        id: number;
        number: string;
        name: string;
        material: string;
        status: ItemStatus;
        family: FamilyBrief | null;
        params_text: string;
        params_label: string;
      })
    | null;
  uses: number;
  projects: number;
}
export interface GeometryResult {
  query: { dims: number[]; volume: number; area: number };
  items: GeometryHit[];
  coverage: GeometryCoverage;
}
export interface GeometryFilters {
  size_min?: number | null;
  size_max?: number | null;
  material?: string;
  family_id?: number | null;
  released_only?: boolean;
  include_restricted?: boolean;
  limit?: number;
}
/** 尺寸顯示：150 × 20 × 20 */
export const fmtDims = (d: number[] | null | undefined) => (d && d.length ? d.map((x) => Math.round(x * 10) / 10).join(" × ") : "—");

// ---------------------------------------------------------------- P50 圖面標註標準化檢查
export type DrawingRuleKind = "require" | "forbid" | "allowed" | "if_then" | "tolerance_min" | "material_match";
export interface StdDocRef {
  id: number;
  full_number: string;
  title: string;
}
export interface DrawingRule {
  id: number;
  code: string;
  name: string;
  kind: DrawingRuleKind;
  kind_label: string;
  category: string;
  category_label: string;
  pattern: string;
  pattern_b: string;
  values: string[];
  threshold: number | null;
  level: "error" | "warning";
  message: string;
  standard_document_id: number | null;
  standard: StdDocRef | null;
  clause: string;
  applies_to: { category_ids?: number[]; project_ids?: number[] };
  seq: number;
  active: boolean;
}
export interface AnnotationFinding {
  rule_id: number | null;
  code: string;
  rule: string;
  kind: DrawingRuleKind;
  level: "error" | "warning";
  message: string;
  value: string;
  page: number | null;
  snippet: string;
  count: number;
  clause: string;
  standard: StdDocRef | null;
}
export interface Annotations {
  roughness?: string[];
  fit?: string[];
  fit_pair?: string[];
  general_tol?: string[];
  tolerances?: string[];
  hardness?: string[];
  heat?: string[];
  thread?: string[];
  materials?: string[];
  item_material?: string;
}
export type AnnotationStatus = "ok" | "warning" | "error" | "no_text" | "unsupported" | "failed";
export interface AnnotationCheckInfo {
  applicable: boolean;
  mode: "off" | "warn" | "block";
  version_id: number | null;
  version_label: string;
  check: {
    id: number;
    status: AnnotationStatus;
    status_label: string;
    findings: AnnotationFinding[];
    annotations: Annotations;
    fit_deviations?: { text: string; size: number; code: string; upper: number; lower: number }[];
    errors: number;
    warnings: number;
    checked_at: string;
    waived: boolean;
    waived_by: string | null;
    waived_at: string | null;
    waive_reason: string;
  } | null;
}
export const ANNOTATION_STATUS: Record<AnnotationStatus, { label: string; color: string }> = {
  ok: { label: "符合", color: "green" },
  warning: { label: "需留意", color: "orange" },
  error: { label: "不符合", color: "red" },
  no_text: { label: "讀不到文字", color: "default" },
  unsupported: { label: "不支援", color: "default" },
  failed: { label: "檢查失敗", color: "default" },
};
export interface AnnotationPrecheck {
  enabled: boolean;
  mode: "off" | "warn" | "block";
  blocked: boolean;
  items: { document_id: number; full_number: string; title: string; messages: string[] }[];
}
export interface AnnotationTestResult {
  annotations: Annotations;
  findings: AnnotationFinding[];
  status: AnnotationStatus;
  document: StdDocRef | null;
}
export interface AnnotationUsage {
  value: string;
  count: number;
  allowed: boolean | null;
  documents: StdDocRef[];
}
export interface AnnotationGroup {
  name: string;
  drawings: number;
  errors: number;
  warnings: number;
  waived: number;
}
export interface AnnotationStats {
  drawings: number;
  checked: number;
  roughness: AnnotationUsage[];
  fit: AnnotationUsage[];
  rules: { code: string; name: string; level: string; count: number; waived: number }[];
  by_designer: AnnotationGroup[];
  by_project: AnnotationGroup[];
  general_tol: { with: number; without: number; values: { value: string; count: number }[] };
}
export interface AnnotationPending extends StdDocRef {
  version_label: string;
  state: string;
  designer: string;
  project: string;
  errors: string[];
  checked_at: string;
}

// ---------------------------------------------------------------- P51 試作樣機問題追蹤
export type ProtoStatus = "open" | "analyzing" | "countermeasure" | "verifying" | "closed" | "rejected";
export const PROTO_STATUS: Record<ProtoStatus, { label: string; color: string }> = {
  open: { label: "待處理", color: "red" },
  analyzing: { label: "分析中", color: "orange" },
  countermeasure: { label: "對策中", color: "gold" },
  verifying: { label: "待驗證", color: "blue" },
  closed: { label: "已結案", color: "green" },
  rejected: { label: "不處理", color: "default" },
};
export const PROTO_BUILD_STATUS: Record<string, { label: string; color: string }> = {
  planning: { label: "準備中", color: "default" },
  building: { label: "組裝中", color: "blue" },
  testing: { label: "試車中", color: "purple" },
  closed: { label: "已結束", color: "green" },
};
export const PROTO_CATEGORIES: Record<string, string> = {
  interference: "干涉",
  assembly: "組裝困難",
  function: "功能不良",
  strength: "強度／變形",
  noise: "噪音振動",
  safety: "安全",
  appearance: "外觀",
  other: "其他",
};
export const PROTO_SEVERITY: Record<string, { label: string; color: string }> = {
  A: { label: "A 停機／安全", color: "red" },
  B: { label: "B 影響功能", color: "orange" },
  C: { label: "C 輕微", color: "default" },
};
export const PROTO_CM_TYPES: Record<string, string> = { design: "改圖", process: "改加工／組裝方式", purchase: "換外購件", none: "不需對策" };
export interface ProtoDocBrief {
  id: number;
  full_number: string;
  doc_number: string | null;
  title: string;
}
export interface ProtoUser {
  id: number;
  username: string;
  display_name: string;
}
export interface ProtoBomRow {
  path: string;
  level: number;
  kind: string;
  number: string;
  name: string;
  revision: string;
  quantity: number;
  total_quantity: number;
  document_id: number | null;
  part_id: number | null;
  issues: number;
  open_issues: number;
}
export interface ProtoBuild {
  id: number;
  code: string;
  name: string;
  seq: number;
  status: string;
  status_label: string;
  project: { id: number; name: string } | null;
  top_document: ProtoDocBrief | null;
  machine: { id: number; serial: string } | null;
  start_date: string | null;
  finish_date: string | null;
  note: string;
  bom_label: string;
  bom_frozen_at: string | null;
  created_by: ProtoUser;
  counts: { total: number; open: number; closed: number; closed_rate: number | null; open_by_severity: Record<string, number> };
  to_verify: number;
  bom?: ProtoBomRow[];
  bom_changed?: number | null;
}
export interface ProtoIssue {
  id: number;
  number: string;
  build: { id: number; code: string };
  title: string;
  category: string;
  category_label: string;
  severity: string;
  status: ProtoStatus;
  status_label: string;
  bom_path: string;
  document: ProtoDocBrief | null;
  document_version_label: string;
  assignee: ProtoUser | null;
  due_date: string | null;
  overdue: boolean;
  countermeasure_type: string;
  ecr: { id: number; number: string; status: string } | null;
  verify_build: { id: number; code: string } | null;
  verify_result: string;
  photo_count: number;
  created_by: ProtoUser;
  created_at: string;
  closed_at: string | null;
  via?: string;
  description?: string;
  root_cause?: string;
  countermeasure?: string;
  reject_reason?: string;
  verify_note?: string;
  verified_by?: ProtoUser | null;
  verified_at?: string | null;
  photos?: { id: number; width: number; height: number; size: number }[];
  comments?: { id: number; kind: string; body: string; user: ProtoUser | null; created_at: string }[];
}
export interface ProtoStats {
  total: number;
  open: number;
  closed_rate: number | null;
  avg_days: number | null;
  builds: { id: number; code: string; total: number; by_severity: Record<string, number>; by_category: Record<string, number>; open: number }[];
  by_category: { category: string; label: string; count: number }[];
  curve: { date: string; found: number; closed: number; open: number }[];
  top_parts: { number: string; title: string; document_id: number; count: number; open: number }[];
  owners: { name: string; open: number; overdue: number }[];
}


// ---------- P52：成本估算與報價 BOM ----------

export type WorkCenterKind = "machining" | "assembly" | "other";
export const WC_KINDS: Record<WorkCenterKind, string> = { machining: "加工", assembly: "組裝", other: "其他" };

export interface WorkCenter {
  id: number;
  code: string;
  name: string;
  kind: WorkCenterKind;
  hourly_rate: number | null;
  setup_rate: number | null;
  is_active: boolean;
  sort: number;
  note: string;
  used: number;
}

export interface ExchangeRateRow {
  currency: string;
  rate_to_twd: number | null;
  updated_at: string | null;
  parts: number;
}

export interface ItemOperationRow {
  id?: number;
  seq?: number;
  work_center_id: number | null;
  work_center?: WorkCenter | null;
  description: string;
  setup_min: number;
  cycle_min: number;
  outsourced: boolean;
  outsource_price: number | null;
  outsource_currency: string;
  unit_cost?: number | null;
  missing?: string;
}

export interface ItemOperations {
  item_id: number;
  number: string;
  name: string;
  units: number;
  operations: ItemOperationRow[];
  unit_cost: number;
  complete: boolean;
  missing: string[];
}

/** 成本類別：依固定順序配色（見 COST_CATS）。 */
export type CostCat = "material" | "treatment" | "machining" | "purchased" | "assembly";
export type CostPart = CostCat | "adjustment" | "overhead" | "contingency";
export const COST_CATS: { key: CostPart; label: string; color: string }[] = [
  { key: "material", label: "材料", color: "#257de0" },
  { key: "treatment", label: "熱處理／表面處理", color: "#f47230" },
  { key: "machining", label: "加工（含委外）", color: "#00b894" },
  { key: "purchased", label: "外購件", color: "#f2a600" },
  { key: "assembly", label: "組裝", color: "#ee7fac" },
  { key: "adjustment", label: "手動調整", color: "#008a17" },
  { key: "overhead", label: "管銷", color: "#6a4ce2" },
  { key: "contingency", label: "預備", color: "#ec4647" },
];
export const ADJ_CATS: Record<string, string> = {
  material: "材料",
  treatment: "處理",
  machining: "加工",
  purchased: "外購",
  assembly: "組裝",
  other: "其他",
};

export type EstimateStatus = "draft" | "approved" | "void";
export const ESTIMATE_STATUS: Record<EstimateStatus, { label: string; color: string }> = {
  draft: { label: "草稿", color: "default" },
  approved: { label: "已核定", color: "green" },
  void: { label: "作廢", color: "red" },
};

export interface CostOp {
  seq: number;
  work_center: string;
  description: string;
  setup_min: number;
  cycle_min: number;
  outsourced: boolean;
  unit_cost: number | null;
  category: CostCat;
}

export interface CostRow {
  path: string;
  level: number;
  kind: "make" | "buy" | "assy" | "unknown";
  number: string;
  name: string;
  revision: string;
  quantity: number;
  total_quantity: number;
  document_id: number | null;
  part_id: number | null;
  item_id: number | null;
  material: string;
  source: "estimate" | "manual" | "part" | "sum" | null;
  note: string;
  partial: boolean;
  unit: Record<CostCat, number>;
  own: Record<CostCat, number>;
  unit_cost: number;
  total_cost: number;
  own_total: number;
  ops: CostOp[];
}

export interface CostMissing {
  path: string;
  number: string;
  name: string;
  total_quantity: number;
  reason: string;
  level: "error" | "warning";
  document_id: number | null;
  part_id: number | null;
  item_id: number | null;
}

export interface CostSummary {
  categories: Record<CostPart, number>;
  share: Record<CostPart, number>;
  direct: number;
  total_cost: number;
  price: number;
  profit: number;
  batch_price: number;
  batch_cost: number;
}

export interface OptionSnap {
  value_id: number;
  group_code: string;
  group_name: string;
  code: string;
  name: string;
}

export interface CostAdjustment {
  id?: number;
  label: string;
  category: string;
  amount: number;
}

export interface CostEstimate {
  id: number;
  number: string;
  title: string;
  customer: string;
  status: EstimateStatus;
  note: string;
  project: { id: number; code: string; name: string } | null;
  top_document: { id: number; full_number: string; title: string } | null;
  number_label: string;
  version_id: number | null;
  version_label: string;
  option_value_ids: number[];
  option_snapshot: OptionSnap[];
  batch_qty: number;
  overhead_pct: number;
  contingency_pct: number;
  margin_pct: number;
  summary: CostSummary;
  complete: boolean;
  missing_count: number;
  frozen_at: string | null;
  copied_from: { id: number; number: string } | null;
  created_by: { id: number; username: string; display_name: string } | null;
  approved_by: { id: number; username: string; display_name: string } | null;
  approved_at: string | null;
  created_at: string | null;
  adjustments: CostAdjustment[];
  rows?: CostRow[];
  missing?: CostMissing[];
  top_ops?: CostOp[];
  top_own?: Record<CostCat, number>;
  stale?: number | null;
  copies?: { id: number; number: string; status: EstimateStatus }[];
}

export interface CostCompareRow {
  number: string;
  name: string;
  kind: CostRow["kind"];
  change: string;
  revision_a: string;
  revision_b: string;
  quantity_a: number;
  quantity_b: number;
  unit_a: number | null;
  unit_b: number | null;
  cost_a: number;
  cost_b: number;
  delta: number;
}

export interface CostCompare {
  a: { id: number; number: string; title: string; status: EstimateStatus; summary: CostSummary };
  b: { id: number; number: string; title: string; status: EstimateStatus; summary: CostSummary };
  rows: CostCompareRow[];
  categories: { category: CostPart; label: string; a: number; b: number; delta: number }[];
  delta: { direct: number; total_cost: number; price: number; profit: number };
}

export const fmtMoney = (v: number | null | undefined, digits = 0) =>
  v === null || v === undefined ? "—" : v.toLocaleString("zh-TW", { minimumFractionDigits: digits, maximumFractionDigits: digits });

// ---------------------------------------------------------------- P53 設計檢查清單 DFM／DFA

export type DfmProcess = "sheet_metal" | "machining" | "turning" | "welding" | "casting" | "molding";
export const DFM_PROCESSES: Record<DfmProcess, string> = {
  sheet_metal: "鈑金",
  machining: "銑削／綜合加工",
  turning: "車削",
  welding: "焊接",
  casting: "鑄造",
  molding: "塑膠射出",
};
export const DFM_SEVERITY: Record<string, { label: string; color: string }> = {
  must: { label: "必須", color: "red" },
  should: { label: "建議", color: "default" },
};
export const DFM_CHECKS: Record<string, string> = {
  "": "人工判定",
  param_min: "參數 ≥ 門檻",
  param_max: "參數 ≤ 門檻",
  param_ratio_min: "參數 ÷ 參考參數 ≥ 門檻",
  param_ratio_max: "參數 ÷ 參考參數 ≤ 門檻",
};
export const DFM_RESULTS: Record<string, { label: string; color: string }> = {
  ok: { label: "符合", color: "green" },
  ng: { label: "不符合", color: "red" },
  na: { label: "不適用", color: "default" },
};
export const DFA_KINDS: Record<string, string> = { make: "自製", assy: "子組立", buy: "外購", fastener: "緊固件" };
export const DFA_HANDLING: Record<string, { label: string; seconds: number }> = {
  easy: { label: "容易取放", seconds: 1.5 },
  orient: { label: "需要轉向對位", seconds: 3.0 },
  small: { label: "細小、易滑或需工具夾取", seconds: 4.0 },
  heavy: { label: "笨重、易纏或需兩人", seconds: 6.0 },
};
export const DFA_INSERTION: Record<string, { label: string; seconds: number }> = {
  snap: { label: "直接放入或卡扣", seconds: 1.5 },
  align: { label: "需對位或扶持", seconds: 3.5 },
  screw: { label: "螺絲鎖付", seconds: 6.0 },
  hard: { label: "受阻擋、需翻面或壓入", seconds: 8.0 },
};
export const DFM_SUBMIT_MODES: Record<string, string> = { off: "不檢查", warn: "送審時提示", block: "有未解決的必須項目不能送審" };

export interface DocBrief {
  id: number;
  full_number: string;
  doc_number: string;
  title: string;
}

export interface DfmRule {
  id: number;
  process: DfmProcess;
  code: string;
  title: string;
  guidance: string;
  severity: "must" | "should";
  check: string;
  param: string;
  ref_param: string;
  value: number | null;
  material_category: string;
  standard_document: DocBrief | null;
  clause: string;
  sort: number;
  is_active: boolean;
  used: number;
}

export interface DfmItem {
  id: number;
  rule_id: number | null;
  process: DfmProcess;
  code: string;
  title: string;
  guidance: string;
  severity: "must" | "should";
  auto_result: "" | "ok" | "ng";
  auto_text: string;
  result: "" | "ok" | "ng" | "na";
  note: string;
  countermeasure: string;
  resolved: boolean;
}

export interface DfmCounts {
  total: number;
  done: number;
  ok: number;
  ng: number;
  na: number;
  must_open: number;
  auto: number;
}

export interface DfmReview {
  id: number;
  document: DocBrief;
  processes: DfmProcess[];
  status: "draft" | "completed";
  note: string;
  version_label: string;
  stale: boolean;
  counts: DfmCounts;
  created_by: UserBrief | null;
  completed_by: UserBrief | null;
  completed_at: string | null;
  created_at: string | null;
  items?: DfmItem[];
  problems?: string[];
}

export interface DfaTotals {
  parts: number;
  lines: number;
  theoretical_min: number;
  fasteners: number;
  fastener_types: number;
  seconds: number;
  minutes: number;
  index: number | null;
  removable: number;
  removable_seconds: number;
  fastener_share: number;
  assembly_cost: number | null;
  assembly_rate: number | null;
  assembly_center: string;
}

export interface DfaRow {
  id: number;
  path: string;
  number: string;
  name: string;
  quantity: number;
  kind: string;
  moves: boolean;
  diff_material: boolean;
  separate: boolean;
  all_needed: boolean;
  handling: string;
  insertion: string;
  note: string;
  idea: string;
  seconds_each: number;
  seconds: number;
  needed: boolean;
  needed_count: number;
  removable: number;
}

export interface DfaCandidate {
  id: number;
  path: string;
  number: string;
  name: string;
  kind: string;
  quantity: number;
  removable: number;
  seconds: number;
  idea: string;
}

export interface DfaAnalysis {
  id: number;
  document: DocBrief;
  version_label: string;
  status: "draft" | "completed";
  note: string;
  stale: boolean;
  totals: DfaTotals;
  copied_from_id: number | null;
  created_by: UserBrief | null;
  completed_at: string | null;
  created_at: string | null;
  rows?: DfaRow[];
  candidates?: DfaCandidate[];
  previous?: { id: number; version_label: string; totals: DfaTotals } | null;
}

export interface DocDfmState {
  review: DfmReview | null;
  suggested: DfmProcess[];
  item: { id: number; number: string; material: string; params: Record<string, unknown>; family: string } | null;
  has_bom: boolean;
  dfa: DfaAnalysis[];
  config: { submit_check: string };
}

export interface DfmPrecheck {
  enabled: boolean;
  mode: string;
  blocked: boolean;
  items: { document_id: number; full_number: string; title: string; reasons: string[]; must_open: number }[];
}

export interface DfmStats {
  reviews: { total: number; draft: number; completed: number; stale: number };
  rules: { code: string; title: string; process: DfmProcess; severity: string; judged: number; ng: number; na: number; auto_ng: number; rate: number }[];
  processes: { process: DfmProcess; label: string; reviews: number; judged: number; ng: number; rate: number }[];
  dfa: (DfaAnalysis & { trend: { id: number; version_label: string; index: number | null; parts: number | null }[] })[];
}

// ---------------------------------------------------------------- P54 機構計算工具箱

export type MechTool = "fit" | "press_fit" | "bearing_fit" | "roller_cam" | "axis_motor" | "main_bearing" | "clamp" | "cam_index" | "cam_lead" | "cam_barrel" | "torsion_stiffness" | "tilt_stiffness" | "index_budget" | "iso230" | "cutting_power" | "spindle_bearing" | "spindle_stiffness" | "swivel_balance" | "bearing_heat" | "thermal_growth" | "lubrication" | "cooling" | "clamp_cylinder" | "hyd_cylinder" | "pipe_loss" | "accumulator" | "air_consumption" | "tailstock" | "worm_gear" | "backlash_gear" | "drive_compare" | "bolt" | "bearing" | "shaft" | "key" | "spring" | "oring" | "oil_seal";
export type MechValue = string | number | null;
export interface MechField {
  key: string;
  label: string;
  unit: string;
  default: MechValue;
  required: boolean;
  type: "number" | "select" | "material" | "textarea";
  options: { value: string; label: string }[];
  help: string;
  show: Record<string, string[]>;
}
export interface MechToolDef {
  key: MechTool;
  label: string;
  group: string;
  standard: string;
  fields: MechField[];
}
export type MechSettings = Record<string, Record<string, number>>;
export interface MechTools {
  tools: MechToolDef[];
  settings: MechSettings;
  setting_labels: Record<string, Record<string, string>>;
  keys: { lo: number; hi: number; b: number; h: number; t1: number }[];
  seal_sizes: Record<string, { D: number; b: number }[]>;
}
export interface MechOutput {
  key: string;
  label: string;
  value: number | null;
  unit: string;
  formula: string;
}
export interface MechCheck {
  name: string;
  value: number;
  unit: string;
  criterion: ">=" | "<=";
  limit: number;
  ok: boolean;
  note?: string;
}
export interface MechResult {
  tool: MechTool;
  inputs: Record<string, MechValue>;
  outputs: MechOutput[];
  checks: MechCheck[];
  ok: boolean;
  notes: string[];
  extra: {
    suggest?: Record<string, number | null>;
    sizes?: { D: number; b: number }[];
    key?: { b: number; h: number; t1: number };
    thread?: Record<string, number>;
    profile?: MechProfile;
    max_work_mass?: number;
    zones?: FitZone[];
    press_preset?: Record<string, MechValue>;
    cam?: MechCam;
    bars?: MechBars[];
    iso230?: MechIso230;
    curves?: MechCurve[];
  };
}
export interface MechCurve {
  title: string;
  unit: string;
  x: (number | null)[];
  x_label: string;
  x_unit: string;
  lines: { name: string; values: (number | null)[] }[];
  limits: { value: number; label: string }[];
  markers: { x: number; y: number; label: string }[];
}
export interface MechBars {
  title: string;
  unit: string;
  items: { label: string; value: number; share: number | null; tag?: string }[];
}
export interface MechIso230 {
  targets: number[];
  up: number[][];
  down: number[][];
  mean_up: number[];
  mean_down: number[];
  s_up: number[];
  s_down: number[];
  b: number[];
  r_i: number[];
  spec_a: number;
}
export interface MechCamCompare {
  key: string;
  label: string;
  vm: number;
  am: number;
  jm: number | null;
  avm: number;
}
export interface MechCam {
  curve: string;
  curves: string[];
  cv_ratio: number;
  compare: MechCamCompare[];
  dimless: Record<string, number[]>;
  x: number[];
  x_label: string;
  x_unit: string;
  series: { key: string; label: string; unit: string; values: (number | null)[] }[];
  pressure: (number | null)[] | null;
  rho: (number | null)[] | null;
  pressure_max: number | null;
  rho_min: number | null;
}
export const CAM_TOOLS: MechTool[] = ["cam_index", "cam_lead", "cam_barrel"];
export interface MechProfile {
  time: number[];
  speed: number[];
  torque: { t0: number; t1: number; value: number; label: string }[];
  rated_t: number;
  max_t: number;
}
export type FitKind = "clearance" | "transition" | "interference";
export interface FitZone {
  title: string;
  items: { label: string; kind: "hole" | "shaft"; upper: number; lower: number }[];
  max_clearance: number;
  min_clearance: number;
  kind: FitKind;
  kind_label: string;
}
export interface CommonFit {
  id: number;
  hole: string;
  shaft: string;
  usage: string;
  sort: number;
  is_active: boolean;
  kind: FitKind | null;
  kind_label: string;
}
export interface FitParse {
  size: number;
  code?: string;
  hole?: string;
  shaft?: string;
  nominal?: number;
  upper_tol?: number;
  lower_tol?: number;
}
export interface BearingFitRow {
  group: "ball" | "roller" | "crossed";
  rotate: "inner" | "outer";
  load: "light" | "normal" | "heavy" | "any";
  d_max: number | null;
  shaft: string;
  housing: string;
}
export interface MechLink {
  run_id: number;
  key: string;
  number?: string;
}
export interface MechLinkSource {
  id: number;
  number: string;
  title: string;
  tool: MechTool;
  tool_label: string;
  ok: boolean;
}
export interface MechSource {
  values: Record<string, MechValue>;
  fields: Record<string, string>;
  links: Record<string, MechLink>;
}
export interface MechDocBrief {
  id: number;
  full_number: string;
  title: string;
  state: string;
}
export interface MechRunRow {
  id: number;
  number: string;
  tool: MechTool;
  tool_label: string;
  title: string;
  ok: boolean;
  ng: string[];
  document: MechDocBrief | null;
  part: { id: number; part_number: string; name: string } | null;
  calc_document: MechDocBrief | null;
  stale: boolean;
  note: string;
  created_by: string | null;
  updated_at: string | null;
  created_at: string | null;
}
export interface MechRun extends MechRunRow {
  inputs: Record<string, MechValue>;
  outputs: MechOutput[];
  checks: MechCheck[];
  stale_fields: { key: string; label: string; old: MechValue; new: MechValue }[];
  source_fields: string[];
  source_links: Record<string, MechLink>;
  notes: string[];
  extra: MechResult["extra"];
  packs?: { id: number; number: string; title: string; variant: string; axis: string }[];
}

// ---------------------------------------------------------------- P69 說明中心

export type HelpAudience = "all" | "engineer" | "approver" | "viewer" | "admin";
export interface HelpArticleRow {
  id: number;
  slug: string;
  title: string;
  category: string;
  category_label: string;
  audience: HelpAudience[];
  paths: string[];
  sort: number;
  published: boolean;
  builtin: boolean;
  edited: boolean;
  updated_at: string;
  updated_by: string | null;
  read: boolean;
  default_newer?: boolean;
}
export interface HelpArticle extends HelpArticleRow {
  body: string;
  default?: { title: string; body: string } | null;
}
export interface HelpList {
  items: HelpArticleRow[];
  categories: Record<string, string>;
  audiences: Record<HelpAudience, string>;
  has_defaults: boolean;
}
export interface HelpStats {
  articles: { id: number; slug: string; title: string; category_label: string; readers: number }[];
  users: {
    id: number;
    name: string;
    role: Role;
    approver: boolean;
    required: number;
    read: number;
    unread: { slug: string; title: string }[];
  }[];
}

// ---------------------------------------------------------------- P68 試點意見回報

export type FeedbackKind = "issue" | "idea" | "question";
export type FeedbackSeverity = "critical" | "normal" | "minor";
export type FeedbackStatus = "new" | "accepted" | "resolved" | "wontfix" | "duplicate";
export const FEEDBACK_KINDS: Record<FeedbackKind, string> = { issue: "問題", idea: "建議", question: "疑問" };
export const FEEDBACK_SEVERITIES: Record<FeedbackSeverity, string> = { critical: "嚴重", normal: "一般", minor: "建議" };
export const FEEDBACK_STATUSES: Record<FeedbackStatus, string> = {
  new: "新回報",
  accepted: "處理中",
  resolved: "已解決",
  wontfix: "不處理",
  duplicate: "重複",
};
export interface FeedbackFile {
  id: number;
  name: string;
  content_type: string;
  size: number;
  auto: boolean;
  comment_id: number | null;
}
export interface FeedbackRow {
  id: number;
  number: string;
  kind: FeedbackKind;
  kind_label: string;
  severity: FeedbackSeverity;
  severity_label: string;
  title: string;
  status: FeedbackStatus;
  status_label: string;
  page_url: string;
  page_title: string;
  reporter: { id: number; name: string } | null;
  assignee: { id: number; name: string } | null;
  due_on: string | null;
  overdue: boolean;
  go_live_item: { id: number; code: string; title: string } | null;
  duplicate_of: { id: number; number: string; title: string } | null;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
  unread: boolean;
  attachments: number;
}
export interface FeedbackComment {
  id: number;
  author: { id: number; name: string } | null;
  body: string;
  system: boolean;
  created_at: string;
  files: FeedbackFile[];
}
export interface FeedbackDetail extends FeedbackRow {
  body: string;
  steps: string;
  client_info: string;
  resolution: string;
  files: FeedbackFile[];
  comments: FeedbackComment[];
  can_handle: boolean;
  can_admin: boolean;
  can_reopen: boolean;
}
export interface FeedbackStats {
  total: number;
  by_status: Record<FeedbackStatus, number>;
  by_severity: Record<FeedbackSeverity, number>;
  open: number;
  critical_open: number;
  overdue: number;
  unassigned: number;
  week_new: number;
  week_resolved: number;
  avg_days: number | null;
  week_start: string;
}

// ---------------------------------------------------------------- P67 舊圖匯入精靈

export type ImportAction = "new" | "revision" | "skip" | "excluded";
export type ImportStatus = "draft" | "analyzing" | "ready" | "running" | "done" | "cancelled" | "failed";
export interface ImportCounts {
  files: number;
  size: number;
  new: number;
  revision: number;
  skip: number;
  excluded: number;
  problem: number;
  todo: number;
  done: number;
  error: number;
  pending: number;
  item_missing: number;
  item_create: number;
  sampled: number;
  checked: number;
  wrong: number;
}
export interface ImportPostprocess {
  items_created?: number;
  items_existing?: number;
  item_errors?: string[];
  content_queued?: number;
  titleblock_queued?: number;
  queue_error?: string;
  versions?: number;
  preview?: Record<string, number>;
  content?: Record<string, number>;
  cad?: Record<string, number>;
  titleblock?: { total: number; done: number };
}
export interface ImportBatch {
  id: number;
  name: string;
  source: "mount" | "upload";
  source_path: string;
  project: { id: number; code: string; name: string } | null;
  folder_as_project: boolean;
  number_regex: string;
  released: boolean;
  status: ImportStatus;
  message: string;
  progress: number;
  total: number;
  sample_size: number;
  cancel_requested: boolean;
  created_by: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  counts: ImportCounts;
  postprocess?: ImportPostprocess;
  default_regex?: string;
  samples?: string[];
}
export interface ImportRow {
  id: number;
  seq: number;
  rel_path: string;
  name: string;
  size: number;
  doc_number: string;
  title: string;
  doc_type: "model_3d" | "drawing_2d" | "other";
  revision: string;
  action: ImportAction;
  problem: string;
  fix_number: string;
  fix_title: string;
  fix_type: string;
  excluded: boolean;
  status: "pending" | "done" | "skipped" | "error";
  error: string;
  document: { id: number; number: string; title: string; revision: string } | null;
  version_id: number | null;
  item_match: "existing" | "part" | "missing" | "none";
  create_item: boolean;
  sampled: boolean;
  check_result: "" | "ok" | "wrong";
  check_note: string;
  checked_by: string | null;
  checked_at: string | null;
}
export interface ImportBrowse {
  available: boolean;
  path: string;
  dirs: string[];
  files: number;
  size: number;
  samples: string[];
  truncated: boolean;
}
export interface ImportRegexResult {
  name: string;
  number: string;
  title: string;
  doc_type: string;
  revision: string;
  problem: string;
}

// ---------------------------------------------------------------- P66 上線驗收

export type GoLiveStage = "deploy" | "pilot" | "rollout";
export type GoLiveStatus = "pass" | "fail" | "na";
export interface GoLiveResult {
  id: number;
  status: GoLiveStatus;
  status_label: string;
  note: string;
  source: "manual" | "auto" | "import" | "accounts" | "maintenance" | "rollout";
  attachment: { name: string; type: string } | null;
  tester: { id: number; name: string } | null;
  created_at: string | null;
}
export interface GoLiveItem {
  id: number;
  code: string;
  stage: GoLiveStage;
  module: string;
  title: string;
  steps: string;
  expected: string;
  kind: "manual" | "auto";
  required: boolean;
  system: string;
  system_label: string;
  system_configured: boolean;
  assignee: { id: number; name: string } | null;
  sort: number;
  active: boolean;
  latest: GoLiveResult | null;
  results: number;
  feedback_open: number;
  history?: GoLiveResult[];
}
export interface GoLiveStageSummary {
  key: GoLiveStage;
  label: string;
  total: number;
  required: number;
  pass: number;
  fail: number;
  na: number;
  pending: number;
  ready: boolean;
  blocking: number;
  critical_feedback: number;
}
export interface GoLiveOverview {
  items: GoLiveItem[];
  stages: GoLiveStageSummary[];
  critical_feedback: number;
  systems: Record<string, boolean>;
  failing: { id: number; stage: GoLiveStage; module: string; title: string; note: string }[];
  mine_pending: number;
  stage_labels: Record<GoLiveStage, string>;
  system_labels: Record<string, string>;
}

// ---------------------------------------------------------------- P65 機種計算包與規格表

export type CalcPackAxisType = "c" | "tilt" | "head" | "spindle" | "common";
export interface CalcPackStatus {
  runs: number;
  ng: number;
  stale: number;
  warnings: number;
  unmet: number;
  released: boolean;
  rev: number | null;
  changed: boolean;
}
export interface CalcPackRunRow {
  id: number;
  number: string;
  tool: MechTool;
  tool_label: string;
  title: string;
  ok: boolean;
  ng: string[];
  stale: boolean;
  updated_at: string | null;
}
export interface CalcPackAxis {
  id: number;
  axis_type: CalcPackAxisType;
  axis_label: string;
  name: string;
  sort: number;
  runs: CalcPackRunRow[];
}
export interface CalcPackSpec {
  id: number;
  axis_id: number | null;
  axis: string;
  key: string;
  label: string;
  label_en: string;
  unit: string;
  run_id: number | null;
  value_key: string;
  mode: "auto" | "public";
  public_value: number | null;
  better: "high" | "low" | "";
  digits: number;
  sort: number;
  calc_value: number | null;
  value: number | null;
  run: { id: number; number: string; tool: MechTool; tool_label: string; ok: boolean; stale: boolean } | null;
  requirement: { id: number; number: string; code: string; title: string; target: string; revision: number; status: string; ok: boolean | null } | null;
  warnings: string[];
}
export interface CalcPackDiff {
  rev: number | null;
  specs: { label: string; axis: string; kind: "added" | "changed" | "removed" | "requirement"; old: number | string | null; new: number | string | null }[];
  runs: { number: string; kind: "added" | "updated" | "removed" }[];
  changed: boolean;
}
export interface CalcPackRow {
  id: number;
  number: string;
  title: string;
  variant: string;
  note: string;
  model_document: MechDocBrief;
  project: { id: number; code: string; name: string } | null;
  calc_document: MechDocBrief | null;
  created_by: string | null;
  created_at: string | null;
  updated_at: string | null;
  status: CalcPackStatus;
}
export interface CalcPack extends CalcPackRow {
  axes: CalcPackAxis[];
  specs: CalcPackSpec[];
  diff: CalcPackDiff;
  releases: { rev: number; note: string; released_by: string | null; released_at: string | null; count: number }[];
}
export const CALC_PACK_AXES: { value: CalcPackAxisType; label: string }[] = [
  { value: "c", label: "C 軸（旋轉）" },
  { value: "tilt", label: "A／B 傾斜軸" },
  { value: "head", label: "搖擺頭" },
  { value: "spindle", label: "主軸" },
  { value: "common", label: "共用（油壓、氣壓、冷卻）" },
];

// ---------------------------------------------------------------- P57 設計階段閘門

export type GateStatus = "open" | "passed" | "conditional" | "failed" | "waived";
export type GateLight = "green" | "yellow" | "red";
export type GateCheckStatus = "ok" | "ng" | "na";
export interface GateCheckDef {
  type: string;
  required: boolean;
  params: { stages?: string[]; severities?: string[] };
}
export interface GateStageDef {
  key: string;
  name: string;
  dr_stage: string;
  milestone: string;
  checks: GateCheckDef[];
  manual: { text: string; hint: string }[];
}
export interface GateTemplate {
  id: number;
  name: string;
  description: string;
  stages: GateStageDef[];
  is_default: boolean;
  is_active: boolean;
  project_count?: number;
}
export interface GateCheckType {
  type: string;
  label: string;
  help: string;
  params: { stages?: string[]; severities?: string[] };
}
export interface GateCheckResult {
  type: string;
  label: string;
  help: string;
  required: boolean;
  status: GateCheckStatus;
  status_label: string;
  detail: string;
  items: { label: string; note: string; link: string }[];
  item_count: number;
}
export interface GateCondition {
  index: number;
  text: string;
  owner: { id: number; display_name: string } | null;
  due_date: string | null;
  done: boolean;
  done_at: string | null;
  overdue: boolean;
}
export interface GateHistory {
  action: "decide" | "reopen" | "waive";
  status: GateStatus;
  by: string;
  at: string;
  comment?: string;
  reason?: string;
  previous?: GateStatus;
  light?: GateLight;
  conditions?: number;
}
export interface ProjectGate {
  key: string;
  name: string;
  index: number;
  dr_stage: string;
  milestone: string;
  checks: GateCheckResult[];
  manual: { text: string; hint: string; done: boolean; by: string | null; at: string | null }[];
  light: GateLight;
  light_label: string;
  missing: string[];
  status: GateStatus;
  status_label: string;
  comment: string;
  conditions: GateCondition[];
  conditions_open: number;
  conditions_overdue: number;
  requested_by: { id: number; display_name: string } | null;
  requested_at: string | null;
  decided_by: { id: number; display_name: string } | null;
  decided_at: string | null;
  snapshot: {
    light: GateLight;
    missing: string[];
    at: string;
    checks: { type: string; label: string; required: boolean; status: GateCheckStatus; detail: string; item_count: number }[];
    manual: { text: string; done: boolean }[];
  } | null;
  changed_since: string[];
  history: GateHistory[];
  ai_check: GateAiCheck | null;
  can_decide: boolean;
  can_edit: boolean;
  can_waive: boolean;
}
export interface GateSetting {
  project_id: number;
  template_id: number | null;
  template: { id: number; name: string } | null;
  approvers: { id: number; display_name: string }[];
  cost_target: number | null;
}
export interface ProjectGates {
  project: { id: number; code: string; name: string };
  setting: GateSetting;
  stages: ProjectGate[];
  can_setting: boolean;
}
export interface GateOverviewCell {
  key: string;
  name: string;
  index: number;
  status: GateStatus;
  status_label: string;
  light: GateLight | null;
  requested: boolean;
  conditions_open: number;
  conditions_overdue: number;
  decided_at: string | null;
}
export interface GateOverview {
  rows: {
    project: { id: number; code: string; name: string };
    template: { id: number; name: string };
    cells: GateOverviewCell[];
    current: string;
    to_sign: number;
  }[];
  stage_names: string[];
}
export interface GateConfig {
  enabled: boolean;
  on_submit: "off" | "warn" | "block";
  remind_days: number;
}
export interface GatePrecheck {
  enabled: boolean;
  on_submit: "off" | "warn" | "block";
  blocked: boolean;
  items: {
    project: { id: number; code: string };
    stage_key: string;
    stage: string;
    status: GateStatus;
    status_label: string;
    for_stage: string;
    for_document: { id: number; full_number: string };
    link: string;
  }[];
}
export const GATE_STATUS_COLOR: Record<GateStatus, string> = {
  open: "default",
  passed: "success",
  conditional: "warning",
  failed: "error",
  waived: "processing",
};

// ---------------------------------------------------------------- P58 標準件規格化

export type StdStatus = "standard" | "nonstandard" | "unchecked";
export const STD_STATUS: Record<StdStatus, { label: string; color: string }> = {
  standard: { label: "標準", color: "green" },
  nonstandard: { label: "非標準", color: "orange" },
  unchecked: { label: "未檢查", color: "default" },
};
export interface StdIssue {
  key: string;
  label: string;
  msg: string;
}
export interface StdCheck {
  checked: boolean;
  standard: boolean | null;
  issues: StdIssue[];
  warnings: StdIssue[];
  name: string;
  model: string;
  missing: string[];
  config?: StdConfig;
}
export interface StdConfig {
  on_nonstandard: "warn" | "block";
  require_reason: boolean;
}
export interface StdBuiltin {
  code: string;
  name: string;
  description: string;
  field_count: number;
  exists: boolean;
  class_id: number | null;
}
export interface StdCleanupRow {
  part_id: number;
  part_number: string;
  name: string;
  model_no: string;
  class_now: { id: number; name: string } | null;
  class_suggest: { id: number; name: string } | null;
  specs_now: Record<string, string | number>;
  specs_suggest: Record<string, string | number>;
  changes: { key: string; label: string; old: unknown; new: string | number }[];
  conflicts: { key: string; label: string; spec: string | number; text: string | number }[];
  name_suggest: string;
  model_suggest: string;
  std_now: StdStatus;
  std_after: StdStatus;
  issues: string[];
  problems: string[];
}
export interface StdStatsRow {
  class_id: number | null;
  class_name: string;
  has_std: boolean;
  standard: number;
  nonstandard: number;
  unchecked: number;
  total: number;
  rate: number | null;
}
export interface StdStats {
  total: { standard: number; nonstandard: number; unchecked: number; all: number; rate: number | null };
  classes: StdStatsRow[];
  nonstandard: { part_id: number; part_number: string; name: string; class_name: string; reason: string }[];
}
export interface CalcPartCriterion {
  key: string;
  label: string;
  op: ">=" | "=" | "~";
  value: number | string;
  unit: string;
}
export interface CalcPartCandidate {
  id: number;
  part_number: string;
  name: string;
  model_no: string;
  manufacturer: string;
  class_name: string;
  preference: Preference;
  std_status: StdStatus;
  lifecycle: string;
  warnings: string[];
  margin: number | null;
  selected: boolean;
}
export interface CalcPartPrefill {
  part_class_id: number | null;
  class_name: string;
  class_code: string;
  specs: Record<string, string | number>;
  name: string;
  model_no: string;
  notes: string;
}
export interface CalcParts {
  supported: boolean;
  criteria: CalcPartCriterion[];
  items: CalcPartCandidate[];
  prefill: CalcPartPrefill | null;
}

// ---------- P70 帳號權限檢查 ----------
export type AccessLevel = "error" | "warning";
export interface AccessFlag {
  code: string;
  level: AccessLevel;
  title: string;
}
export interface AccessRow {
  id: number;
  username: string;
  display_name: string;
  department: string;
  role: Role;
  auth_source: "local" | "ldap";
  email: string;
  status: "active" | "disabled" | "pending";
  groups: string[];
  /** P104：每個模組的實際等級，例「圖面與文件：可編輯」 */
  permissions: string[];
  steps: string[];
  delegations: string[];
  last_login: string | null;
  flags: AccessFlag[];
}
export interface AccessOverview {
  rows: AccessRow[];
  departments: string[];
  summary: { errors: number; warnings: number };
}
export interface AccessCheck {
  code: string;
  level: AccessLevel;
  title: string;
  detail: string;
  users: { id: number; name: string; username: string }[];
  link: string;
}
export interface AccessChecks {
  items: AccessCheck[];
  errors: number;
  warnings: number;
}
export interface SimApprover {
  id: number;
  name: string;
  delegates: string[];
}
export interface SimStep {
  name: string;
  applies: boolean;
  reason: string;
  condition: string;
  order: number | null;
  groups: { group: string; mode: "any" | "all"; blocked: boolean; excluded_submitter: boolean; approvers: SimApprover[] }[];
}
export interface SimResult {
  template: { id: number; name: string; is_default: boolean; from_project: boolean } | null;
  steps: SimStep[];
  blocked: boolean;
  error: string;
}
export interface HandoverItem {
  id: number;
  title: string;
  link: string;
}
export interface HandoverInfo {
  user: { id: number; name: string; username: string; status: AccessRow["status"]; department: string; role: Role; auth_source: string };
  transferable: { key: string; label: string; items: HandoverItem[] }[];
  manual: { key: string; label: string; hint: string; items: HandoverItem[] }[];
  groups: { id: number; name: string; ldap_group: string }[];
}
export interface HandoverResult {
  moved: Record<string, number>;
  total: number;
  groups: string[];
  delegated: boolean;
  disabled: boolean;
}

// ---------- P71 例行維護 ----------
export type MaintFrequency = "weekly" | "monthly" | "quarterly" | "yearly";
export type MaintState = "overdue" | "auto_failed" | "due_soon" | "ok" | "unscheduled" | "inactive";
export interface MaintRun {
  id: number;
  due_on: string | null;
  status: "done" | "issue" | "skipped";
  status_label: string;
  note: string;
  source: "manual" | "auto";
  attachment: { name: string; type: string } | null;
  performed_by: { id: number; name: string } | null;
  created_at: string | null;
}
export interface MaintTask {
  id: number;
  code: string;
  title: string;
  frequency: MaintFrequency;
  frequency_label: string;
  steps: string;
  expected: string;
  link: string;
  auto_check: string;
  auto_label: string;
  assignee: { id: number; name: string } | null;
  backup: { id: number; name: string } | null;
  next_due: string | null;
  days_left: number | null;
  remind_days: number;
  active: boolean;
  sort: number;
  builtin: boolean;
  edited: boolean;
  state: MaintState;
  auto_message: string;
  last: MaintRun | null;
  runs: number;
  history?: MaintRun[];
}
export interface MaintOverview {
  items: MaintTask[];
  summary: { overdue: number; due_soon: number; auto_failed: number; unassigned: number; done_this_month: number; auto_this_month: number };
  frequencies: Record<MaintFrequency, string>;
  auto_checks: Record<string, string>;
  today: string;
  is_admin: boolean;
}

// ---------------------------------------------------------------- P72 全面上線
export type PlanState = "not_started" | "importing" | "checking" | "problem" | "done";
export interface ImportBatchCounts {
  files: number;
  done: number;
  pending: number;
  error: number;
  todo: number;
  sampled: number;
  checked: number;
  wrong: number;
}
export interface ImportPlan {
  id: number;
  name: string;
  source_path: string;
  est_files: number;
  note: string;
  owner: { id: number; name: string } | null;
  due_on: string | null;
  sort: number;
  active: boolean;
  state: PlanState;
  overdue: boolean;
  due_soon: boolean;
  batch: { id: number; name: string; status: string; counts: ImportBatchCounts } | null;
}
export interface ImportPlansOverview {
  items: ImportPlan[];
  summary: { total: number; done: number; overdue: number; files: number; est_files: number };
  states: Record<PlanState, string>;
}
export interface PlanSuggestion {
  name: string;
  source_path: string;
  files: number;
  size: number;
  truncated: boolean;
}
export interface NasScan {
  id: number;
  scanned_at: string;
  cutover: string | null;
  files: number;
  new_files: number;
  folders: Record<string, number>;
  samples: { path: string; mtime: string; size: number }[];
  truncated: boolean;
  trigger: "manual" | "auto";
}
export interface NasOverview {
  cutover: { date: string | null; message: string; announced_at: string | null; announced_by: string | null; announced_to: number };
  default_message: string;
  available: boolean;
  active_users: number;
  checks: { key: string; label: string; ok: boolean; detail: string }[];
  scans: NasScan[];
}
export interface GoLiveFailing {
  id: number;
  stage: GoLiveStage;
  module: string;
  title: string;
  note: string;
}
export type SignoffStatus = "open" | "approved" | "rejected" | "cancelled";
export interface GoLiveSignoff {
  id: number;
  title: string;
  go_live_on: string | null;
  status: SignoffStatus;
  note: string;
  snapshot: { taken_at?: string; stages?: GoLiveStageSummary[]; failing?: GoLiveFailing[]; blocking?: number };
  created_by: { id: number; name: string } | null;
  created_at: string | null;
  closed_at: string | null;
  has_report: boolean;
  signatures: { id: number; user: { id: number; name: string } | null; role_label: string; status: "pending" | "approved" | "rejected"; comment: string; signed_at: string | null }[];
  approved: number;
  can_sign: boolean;
}
export interface SignoffsOverview {
  items: GoLiveSignoff[];
  states: Record<SignoffStatus, string>;
  readiness?: { stages: GoLiveStageSummary[]; failing: GoLiveFailing[] };
}

// ---------------------------------------------------------------- P73 效能：慢請求
export interface SlowRequestRoute {
  method: string;
  route: string;
  count: number;
  p95_ms: number;
  max_ms: number;
  avg_queries: number;
  last_at: string;
}
export interface SlowRequestRow {
  id: number;
  created_at: string;
  method: string;
  route: string;
  status_code: number;
  duration_ms: number;
  queries: number;
  db_ms: number;
  user: string | null;
}
export interface SlowRequestSummary {
  threshold_ms: number;
  days: number;
  total: number;
  last_24h: number;
  routes: SlowRequestRoute[];
  recent: SlowRequestRow[];
}

// ---------------------------------------------------------------- 現場平板看圖（P74）

export type ShopVerdict = "latest" | "superseded" | "obsolete" | "unreleased" | "unknown_revision";
export interface ShopVersion {
  id: number;
  revision: string;
  full_number: string;
  filename: string;
  ext: string;
  released_at: string | null;
  /** 看圖用的 PDF；null 表示沒有 PDF（例如只有 3D 檔） */
  pdf_url: string | null;
  thumbnail_url: string;
  qr_token: string;
}
export interface ShopMatch {
  document_id: number;
  doc_number: string;
  number: string;
  title: string;
  doc_type: DocType;
  doc_type_label: string;
  state: string;
  verdict: ShopVerdict;
  scanned: ShopVersion | null;
  scanned_revision: string | null;
  latest: ShopVersion | null;
  changes: { kind: "review" | "ecr" | "ecn"; label: string; number: string; title: string }[];
}
export interface ShopDoc extends ShopMatch {
  selected: ShopVersion | null;
}
export interface ShopLookup {
  kind: "qr" | "document" | "machine" | "gauge";
  code: string;
  serial?: string;
  gauge_id?: number;
  number?: string;
  matches: ShopMatch[];
}
export interface ShopMachineRow {
  level: number;
  path: string;
  find_no: string;
  kind: "document" | "part" | "unresolved";
  number: string;
  name: string;
  quantity: number;
  total_quantity: number;
  unit: string;
  document_id: number | null;
  revision: string | null;
  current_revision: string | null;
  lag: boolean;
  obsolete: boolean;
  version: ShopVersion | null;
}
export interface ShopMachine {
  /** P83：機台 id（舊的離線快取可能沒有） */
  id?: number;
  serial: string;
  status: string;
  status_label: string;
  customer: string;
  site: string;
  order_no: string;
  shipped_on: string | null;
  config_frozen_at: string | null;
  config_as_of: string | null;
  options_label: string;
  model: { id: number; number: string; title: string };
  /** frozen：依出貨凍結的組態；latest：尚未凍結，用目前發行版展開 */
  basis: "frozen" | "latest";
  rows: ShopMachineRow[];
  lag_count: number;
}
export interface ShopRecent {
  document_id: number;
  number: string;
  title: string;
  doc_type_label: string;
  viewed_at: string;
  viewed_revision: string | null;
  viewed_version_id: number | null;
  latest: ShopVersion | null;
  verdict: ShopVerdict;
}
export interface ShopSettings {
  offline_limit: number;
  idle_logout_minutes: number;
}

// ---------------------------------------------------------------- 組立作業指導書與組裝紀錄（P75）

export type WiCheckKind = "torque" | "measure" | "check" | "text" | "preload" | "clamp" | "lube";
export const WI_CHECK_KINDS: Record<WiCheckKind, string> = { torque: "扭力", measure: "量測", check: "確認", text: "記錄", preload: "預壓調整", clamp: "夾緊測試", lube: "潤滑加注" };
export interface WiCheck {
  key: string;
  label: string;
  kind: WiCheckKind;
  /** 規定值（公稱）；upper／lower 是相對公稱的上下公差，留空表示不限 */
  nominal: number | null;
  upper: number | null;
  lower: number | null;
  unit: string;
  required: boolean;
  photo: boolean;
  spec?: string;
  kind_label?: string;
  /** P81：發行中管制計畫標記的特殊特性 */
  special?: SpecialMark;
}
export interface WiStep {
  seq: number;
  title: string;
  body: string;
  caution: string;
  tools: string;
  parts: string;
  image_key: string;
  image_url: string | null;
  image_w: number;
  image_h: number;
  checks: WiCheck[];
  /** P95 */
  view3d: WiView3d | null;
  bom_items: WiBomItem[];
  fasteners: WiFastener[];
  /** 送出時依螺絲產生扭力檢查項（不儲存） */
  torque_checks?: boolean;
}
/** P95：步驟 3D 畫面 */
export interface WiView3d {
  pos: number[];
  target: number[];
  hidden: string[];
  highlight: string[];
  explode: { f: number; level: "top" | "all" };
  section: { axis: "x" | "y" | "z"; pos: number; flip: boolean } | null;
}
export interface WiBomItem {
  line_id: number | null;
  find_no: string;
  number: string;
  name: string;
  qty: number;
  unit: string;
  document_id: number | null;
}
export interface WiFastener {
  size: string;
  grade: string;
  qty: number;
  torque: number | null;
  note: string;
}
export interface WiBomLine extends WiBomItem {
  kind: string;
  used: number;
  steps: number[];
  state: "ok" | "missing" | "short" | "over";
}
export interface WiBomUsage {
  lines: WiBomLine[];
  extra: (WiBomItem & { seq: number })[];
  warnings: string[];
  summary: { total: number; missing: number; mismatch: number; extra: number };
}
export interface TorqueTable {
  grades: string[];
  tol: number;
  rows: { size: string; values: Record<string, number> }[];
  /** JIS B 1083：T = K·d·Ff，Ff = ratio·σy·As */
  basis?: { standard: string; k: number; ratio: number };
}
export interface WiModel {
  is_model: boolean;
  url: string;
  ext: string;
  fallback: { url: string; ext: string } | null;
  version: { id: number; label: string };
  document_id: number;
  stale: boolean;
}
export interface WiAiStep {
  seq: number;
  body: string;
  caution: string;
  tools: string;
  checks: WiCheck[];
  refs: number[];
}
export interface WiAiDraft {
  id: number;
  wi_id: number;
  status: "draft" | "applied" | "dismissed";
  data: { steps: WiAiStep[]; notes: { text: string; refs: number[] }[] };
  sources: { n: number; type: string; type_label: string; number: string; title: string; link: string }[];
  provider: string;
  model: string;
  created_by: string;
  created_at: string | null;
}
export interface WiDocBrief {
  id: number;
  doc_number: string;
  full_number: string;
  title: string;
  doc_type: string;
  released_revision: string | null;
}
export type WiStatus = "draft" | "released" | "obsolete";
export type WiKind = "assembly" | "final_test";
export const WI_KINDS: Record<WiKind, string> = { assembly: "組裝", final_test: "出廠檢驗" };
export interface WorkInstructionBrief {
  id: number;
  number: string;
  rev: number;
  title: string;
  kind: WiKind;
  kind_label: string;
  status: WiStatus;
  status_label: string;
  document: WiDocBrief;
  based_on_revision: string | null;
  stale: boolean;
  step_count: number;
  check_count: number;
  created_by: string;
  released_by: string;
  released_at: string | null;
  updated_at: string | null;
}
export interface WorkInstruction extends WorkInstructionBrief {
  note: string;
  steps: WiStep[];
  problems: string[];
  /** P95：用料檢查等提醒（不擋發行） */
  warnings: string[];
  model: WiModel | null;
}
export interface DocumentWorkInstruction {
  document: WiDocBrief;
  released: WorkInstruction | null;
  draft: WorkInstruction | null;
  history: WorkInstructionBrief[];
  record_count: number;
  kind: WiKind;
  kinds: Partial<Record<WiKind, number>>;
}
export type AssemblyResult = "pass" | "fail" | "na" | "";
export interface AssemblyEntry {
  value: number | null;
  text: string;
  result: AssemblyResult;
  note: string;
  photo_url: string | null;
  gauge_id?: number | null;
  by: string;
  at: string | null;
}
export interface AssemblyCheck extends WiCheck {
  entry: AssemblyEntry | null;
}
export interface AssemblyStep extends Omit<WiStep, "checks"> {
  checks: AssemblyCheck[];
  done: AssemblyEntry | null;
  missing: string[];
}
export interface AssemblyRecordBrief {
  id: number;
  number: string;
  kind: WiKind | "calibration";
  service_order_id?: number | null;
  kind_label: string;
  status: "in_progress" | "completed";
  status_label: string;
  machine: { id: number; serial: string; customer: string };
  document: WiDocBrief;
  wi: { id: number | null; number: string; rev: number; title: string };
  step_total: number;
  done: number;
  fail: number;
  deviation: boolean;
  started_by: string;
  started_at: string | null;
  completed_by: string;
  completed_at: string | null;
}
export interface AssemblyRecord extends AssemblyRecordBrief {
  based_on_revision: string | null;
  steps: AssemblyStep[];
  model: WiModel | null;
  deviation_note: string;
  deviation_by: string;
}
export type AssemblyState = "not_started" | "in_progress" | "completed" | "deviation";
export const ASSEMBLY_STATE: Record<AssemblyState, { label: string; color: string }> = {
  not_started: { label: "未開始", color: "default" },
  in_progress: { label: "進行中", color: "processing" },
  completed: { label: "已完成", color: "success" },
  deviation: { label: "特採放行", color: "warning" },
};
export interface MachineAssemblyItem {
  kind: WiKind;
  kind_label: string;
  document: WiDocBrief;
  wi: WorkInstructionBrief | null;
  record: AssemblyRecordBrief | null;
  state: AssemblyState;
  required: boolean;
}
export interface MachineAssemblyStatus {
  machine: { id: number; serial: string; status: string };
  items: MachineAssemblyItem[];
  missing: number;
}
export interface AssemblySettings {
  ship_check: "off" | "warn" | "block";
  /** P95 鎖緊扭力表 */
  torque?: TorqueTable;
}

/** 檢查項規格範圍（前端即時判定用，與後端 assembly.limits 一致） */
export function wiLimits(c: Pick<WiCheck, "nominal" | "upper" | "lower">): [number | null, number | null] {
  if (c.nominal == null) return [null, null];
  return [c.lower != null ? c.nominal + c.lower : null, c.upper != null ? c.nominal + c.upper : null];
}

export function wiJudge(c: Pick<WiCheck, "nominal" | "upper" | "lower">, v: number | null | undefined): "pass" | "fail" | null {
  if (v == null || Number.isNaN(v)) return null;
  const [lo, hi] = wiLimits(c);
  const tol = 1e-9 * Math.max(1, Math.abs(v), Math.abs(lo ?? 0), Math.abs(hi ?? 0));
  if (lo != null && v < lo - tol) return "fail";
  if (hi != null && v > hi + tol) return "fail";
  return "pass";
}

// ---------------------------------------------------------------- P76 出貨文件包

export type ShipRevMode = "machine" | "latest";
export const SHIP_REV_MODES: Record<ShipRevMode, string> = { machine: "照機台組態版次", latest: "最新發行版" };
export interface ShipDocDef {
  id: number;
  document: WiDocBrief;
  label: string;
  revision_mode: ShipRevMode;
  revision_mode_label: string;
  sort: number;
  lang: DocLang | "";
}
export interface ShipDocDefs {
  model: WiDocBrief;
  items: ShipDocDef[];
  models: WiDocBrief[];
}
export type ShipSectionStatus = "ok" | "warn" | "missing" | "incomplete";
export const SHIP_SECTION_STATUS: Record<ShipSectionStatus, { label: string; color: string }> = {
  ok: { label: "完成", color: "success" },
  warn: { label: "提醒", color: "warning" },
  missing: { label: "缺少", color: "error" },
  incomplete: { label: "未完成", color: "error" },
};
export interface ShipDocItem {
  def_id: number;
  label: string;
  document: WiDocBrief;
  revision_mode: ShipRevMode;
  version: { id: number; revision: string; full_number: string; filename: string } | null;
  status: "ok" | "missing";
  note: string;
}
export interface ShipRecordItem {
  document: WiDocBrief;
  state: AssemblyState;
  required: boolean;
  record: Pick<AssemblyRecordBrief, "id" | "number" | "status" | "done" | "step_total" | "fail" | "deviation" | "completed_by" | "completed_at"> | null;
}
export interface ShipSection {
  key: "cert" | "config" | "final_test" | "assembly" | "precision" | "clamp" | "lube" | "docs" | "spares" | "translation";
  label: string;
  status: ShipSectionStatus;
  test_id?: number | null; // P97 精度檢驗
  record_id?: number | null; // P101 潤滑加注紀錄
  status_label: string;
  note: string;
  items?: (ShipDocItem | ShipRecordItem)[];
  count?: number;
  // P84：translation 部分
  lang?: DocLang;
  missing?: number;
  suggested?: number;
  total?: number;
  samples?: string[];
  link?: string;
}
export interface ShipPreview {
  sections: ShipSection[];
  problems: string[];
  ready: boolean;
  lang: DocLang;
  lang_label: string;
  bilingual: boolean;
}
export type ShipPackageStatus = "draft" | "approved" | "cancelled";
export const SHIP_PACKAGE_STATUS: Record<ShipPackageStatus, { label: string; color: string }> = {
  draft: { label: "待核准", color: "processing" },
  approved: { label: "已核准", color: "success" },
  cancelled: { label: "已作廢", color: "default" },
};
export interface ShipPackageBrief {
  id: number;
  number: string;
  status: ShipPackageStatus;
  status_label: string;
  machine: {
    id: number;
    serial: string;
    customer: string;
    status: string;
    shipped_on: string | null;
    model: { id: number; doc_number: string; title: string };
  };
  approved_by: string;
  approved_at: string | null;
  created_by: string;
  created_at: string | null;
  pdf_pages: number;
  cancel_reason: string;
  link: { state: "none" | "active" | "expired"; url: string | null; expires_on: string | null };
  downloads: number;
  changes: string[];
  lang: DocLang;
  bilingual: boolean;
}
export interface ShipPackage extends ShipPackageBrief {
  cert_note: string;
  contents: { label: string; note: string }[];
  download_log: { at: string; kind: "pdf" | "zip"; ip: string }[];
}
export interface ShipMachineView {
  machine: { id: number; serial: string; status: string; frozen: boolean };
  preview: ShipPreview;
  package: ShipPackage | null;
  history: ShipPackageBrief[];
  can_edit: boolean;
  can_approve: boolean;
  settings: { require_package: boolean; link_days: number };
}
export interface ShipDocsSettings {
  require_package: boolean;
  qa_group_id: number | null;
  qa_group_name?: string | null;
  link_days: number;
  watermark: boolean;
  watermark_text: string;
  cert_note: string;
  require_translations: boolean;
  include_comp_report?: boolean; // P98
}
export interface ShipPublic {
  company: string;
  number: string;
  serial: string;
  model: string;
  customer: string;
  shipped_on: string | null;
  approved_at: string | null;
  expires_on: string | null;
  pages: number;
  contents: { label: string; note: string }[];
  lang: DocLang;
  bilingual: boolean;
}

// ---------------------------------------------------------------- P77：機台服務履歷與保固

export type WarrantyState = "none" | "active" | "expiring" | "expired";
export const WARRANTY_COLOR: Record<WarrantyState, string> = { none: "default", active: "success", expiring: "warning", expired: "error" };
export type WarrantyBasis = "shipped" | "accepted";
export interface Warranty {
  start: string | null;
  end: string | null;
  months: number;
  basis: WarrantyBasis;
  basis_label: string;
  source: "policy" | "default" | "override";
  source_label: string;
  state: WarrantyState;
  state_label: string;
  days_left: number | null;
  note: string;
  override_note: string;
  accepted_on: string | null;
  shipped_on: string | null;
}
export interface WarrantyPolicy {
  model_id: number;
  defined: boolean;
  months: number;
  basis: WarrantyBasis;
  note: string;
  default: { months: number; basis: WarrantyBasis };
}
export interface ServiceSettings {
  months: number;
  basis: WarrantyBasis;
  remind_days: number;
  group_id: number | null;
  group_name?: string | null;
}
export interface ServiceMachineBrief {
  id: number;
  serial: string;
  customer: string;
  status: string;
  model: { id: number; doc_number: string; title: string };
}
export interface WarrantyRow extends Warranty {
  machine: ServiceMachineBrief;
}
export type ServiceType = "repair" | "maintenance" | "calibration" | "retrofit" | "inspection";
export const SERVICE_TYPES: Record<ServiceType, string> = {
  repair: "維修",
  maintenance: "保養",
  calibration: "精度校正",
  retrofit: "改裝",
  inspection: "巡檢",
};
export type ServiceStatus = "open" | "in_progress" | "done" | "cancelled";
export const SERVICE_STATUS: Record<ServiceStatus, { label: string; color: string }> = {
  open: { label: "待處理", color: "default" },
  in_progress: { label: "處理中", color: "processing" },
  done: { label: "已完成", color: "success" },
  cancelled: { label: "已作廢", color: "default" },
};
export interface ServiceOrderBrief {
  id: number;
  number: string;
  type: ServiceType;
  type_label: string;
  status: ServiceStatus;
  status_label: string;
  machine: ServiceMachineBrief;
  problem: string;
  reported_on: string | null;
  scheduled_on: string | null;
  in_warranty: boolean;
  assignee: { id: number; name: string } | null;
  overdue: boolean;
  completed_at: string | null;
  completed_by: string;
  created_at: string | null;
  part_count: number;
  quote: { id: number; number: string } | null;
  field_report: { id: number; number: string } | null;
}
export interface ServicePart {
  id: number;
  kind: "document" | "part";
  config_line_id: number | null;
  document_id: number | null;
  part_id: number | null;
  number: string;
  name: string;
  old_number: string;
  old_revision: string | null;
  new_revision: string | null;
  change: string;
  quantity: number;
  chargeable: boolean;
  note: string;
  applied: boolean;
  retrofits: number;
}
export interface ServiceConfigLine {
  id: number;
  level: number;
  kind: "document" | "part";
  number: string;
  name: string;
  revision: string | null;
  document_id: number | null;
  part_id: number | null;
  quantity: number;
}
export interface CalibrationRow {
  step: string;
  label: string;
  spec: string;
  unit: string;
  factory: number | null;
  now: number | null;
  diff: number | null;
  result: string;
}
export interface ServiceOrder extends ServiceOrderBrief {
  cause: string;
  action: string;
  warranty_reason: string;
  labor_hours: number | null;
  started_at: string | null;
  created_by: string;
  cancel_reason: string;
  customer_signer: string;
  signed_at: string | null;
  signature_url: string | null;
  parts: ServicePart[];
  photos: { id: number; url: string; caption: string; by: string; at: string | null }[];
  calibration: { record: AssemblyRecordBrief; factory: AssemblyRecordBrief | null; rows: CalibrationRow[] } | null;
  /** P83：精度校正工單的控制器參數校正前／後版本 */
  cal_params: CalParams | null;
  warranty: Warranty;
  config: ServiceConfigLine[];
  frozen: boolean;
  can_work: boolean;
  can_edit: boolean;
  can_reopen: boolean;
}
export interface ServiceMachineView {
  machine: ServiceMachineBrief & { shipped_on: string | null; frozen: boolean };
  warranty: Warranty;
  orders: ServiceOrderBrief[];
  open_reports: { id: number; number: string; description: string; created_at: string | null }[];
  can_edit: boolean;
}
export interface ServiceEvent {
  at: string;
  kind: string;
  title: string;
  detail: string;
  link: string | null;
}

// ---------------------------------------------------------------- 品質異常與 8D 改善（P78）

export type QiSeverity = "minor" | "major" | "critical";
export type QiStatus = "open" | "containment" | "analysis" | "action" | "verify" | "pending_approval" | "closed" | "cancelled";
export type QiStage = "containment" | "corrective" | "preventive";
export type QiSourceType = "manual" | "assembly_record" | "inspection" | "field_report" | "service_order" | "prototype_issue" | "gauge" | "spc_alarm";
export type QiVendorStatus = "none" | "requested" | "replied" | "accepted" | "rejected";
export const QI_SEVERITY: Record<QiSeverity, { label: string; color: string }> = {
  critical: { label: "嚴重", color: "red" },
  major: { label: "主要", color: "orange" },
  minor: { label: "輕微", color: "default" },
};
export const QI_CATEGORIES: Record<string, string> = {
  dimension: "尺寸",
  appearance: "外觀",
  function: "功能",
  accuracy: "精度",
  assembly: "組裝",
  material: "材料",
  document: "文件",
  other: "其他",
};
export const QI_RESP: Record<string, string> = { unknown: "未判定", internal: "內部", vendor: "廠商", customer: "客戶" };
export const QI_COSTS: Record<string, string> = { scrap: "報廢", rework: "重工", labor: "工時", outsourcing: "外部費用", freight: "運費", other: "其他" };
export const QI_STATUS_COLOR: Record<QiStatus, string> = {
  open: "default",
  containment: "processing",
  analysis: "processing",
  action: "processing",
  verify: "processing",
  pending_approval: "warning",
  closed: "success",
  cancelled: "default",
};
export const QI_FLOW: { key: QiStatus; title: string }[] = [
  { key: "open", title: "D1-D2 問題" },
  { key: "containment", title: "D3 圍堵" },
  { key: "analysis", title: "D4 原因" },
  { key: "action", title: "D5-D6 對策" },
  { key: "verify", title: "D7 預防" },
  { key: "pending_approval", title: "D8 核准" },
];
export interface QiBrief {
  id: number;
  number: string;
  title: string;
  severity: QiSeverity;
  severity_label: string;
  category: string;
  category_label: string;
  status: QiStatus;
  status_label: string;
  full: boolean;
  source: { type: QiSourceType; label: string; id: number | null; number: string };
  machine: { id: number; serial: string; model: string } | null;
  document: { id: number; full_number: string; title: string } | null;
  vendor: { id: number; name: string } | null;
  responsibility: string;
  responsibility_label: string;
  owner: { id: number; name: string } | null;
  due_on: string | null;
  overdue: boolean;
  cost: number;
  vendor_status: QiVendorStatus;
  vendor_status_label: string;
  created_at: string;
  closed_at: string | null;
  actions_open: number;
}
export interface QiAction {
  id: number;
  stage: QiStage;
  stage_label: string;
  text: string;
  evidence: string;
  owner: { id: number; name: string } | null;
  due_on: string | null;
  done_at: string | null;
  done_by: string;
  overdue: boolean;
  can_edit: boolean;
}
export interface QiCost {
  id: number;
  kind: string;
  kind_label: string;
  qty: number | null;
  amount: number;
  note: string;
  recoverable: boolean;
  recovered_amount: number;
}
export interface QiCostTotals {
  by_kind: Record<string, number>;
  total: number;
  recoverable: number;
  recovered: number;
}
export interface QiFile {
  id: number;
  name: string;
  url: string;
  image: boolean;
  size: number;
  from_vendor: boolean;
  by: string;
  at: string;
}
export interface QiReply {
  root_cause?: string;
  escape_point?: string;
  corrective?: string;
  implemented_note?: string;
  preventive?: string;
  contact?: string;
  reject_reason?: string;
}
export interface QiDetail extends QiBrief {
  source_link: string | null;
  lot_no: string;
  qty_affected: number | null;
  part: { id: number; part_number: string; name: string } | null;
  team: { id: number; name: string }[];
  description: string;
  containment: string;
  root_cause: string;
  why_analysis: string[];
  escape_point: string;
  corrective: string;
  implemented_note: string;
  implemented_on: string | null;
  preventive: string;
  closing_note: string;
  submitted_by: string;
  submitted_at: string | null;
  closed_by: string;
  cancel_reason: string;
  created_by: string;
  actions: QiAction[];
  costs: QiCost[];
  cost_totals: QiCostTotals;
  files: QiFile[];
  logs: { id: number; kind: string; body: string; by: string; at: string }[];
  ecr: { id: number; number: string } | null;
  lesson: { id: number; number: string } | null;
  fmea_row: { id: number; fmea_id: number; fmea: string; failure_mode: string } | null;
  vendor_link: { state: "none" | "active" | "expired"; url: string | null; expires_on: string | null; requested_at: string | null; email: string };
  vendor_reply: QiReply;
  vendor_reply_at: string | null;
  next_problems: string[];
  can_work: boolean;
  can_edit: boolean;
  can_approve: boolean;
  can_reopen: boolean;
  can_cost: boolean;
}
export interface QiGroupRow {
  key: string | number;
  label: string;
  count: number;
  open: number;
  cost: number;
}
export interface QiStats {
  since: string | null;
  until: string | null;
  total: number;
  open: number;
  closed: number;
  overdue: number;
  avg_close_days: number | null;
  cost: QiCostTotals;
  by_severity: QiGroupRow[];
  by_category: QiGroupRow[];
  by_responsibility: QiGroupRow[];
  by_source: QiGroupRow[];
  by_vendor: QiGroupRow[];
  by_model: QiGroupRow[];
  by_document: QiGroupRow[];
  repeats: { kind: string; kind_label: string; id: number; label: string; category: string; category_label: string; count: number; numbers: string[] }[];
}
export interface QiVendorRow {
  vendor: { id: number; name: string; code: string };
  count: number;
  open: number;
  vendor_responsible: number;
  requested: number;
  replied: number;
  reply_rate: number | null;
  avg_reply_days: number | null;
  repeats: number;
  cost: number;
  recoverable: number;
  recovered: number;
  /** P80：進料檢驗管制項目的 Cpk（資料足夠的項目數、低於目標的項目數、最差 Cpk） */
  cpk_items: number;
  cpk_low: number;
  cpk_worst: number | null;
}
export interface QiSettings {
  approver_group_id: number | null;
  approver_group_name?: string | null;
  due_days: Record<QiSeverity, number>;
  link_days: number;
}
export interface QiPublic {
  company: string;
  number: string;
  title: string;
  severity_label: string;
  category_label: string;
  description: string;
  containment: string;
  document: string;
  part: string;
  lot_no: string;
  qty_affected: number | null;
  vendor: string;
  expires_on: string | null;
  files: { id: number; name: string; image: boolean; from_vendor: boolean }[];
  status: QiVendorStatus;
  can_reply: boolean;
  reply: QiReply;
  reject_reason: string;
  replied_at: string | null;
}

// ---------------------------------------------------------------- P79：量具與治具管理

export type GaugeKind = "gauge" | "instrument" | "fixture" | "checking";
export type GaugeStatus = "active" | "calibrating" | "out_of_service" | "scrapped";
export type GaugeCalType = "external" | "internal" | "none";
export type GaugeValidity = "valid" | "due_soon" | "invalid";
export interface GaugeBrief {
  id: number;
  number: string;
  kind: GaugeKind;
  kind_label: string;
  name: string;
  spec: string;
  maker: string;
  model_no: string;
  serial_no: string;
  location: string;
  owner: { id: number; name: string } | null;
  status: GaugeStatus;
  status_label: string;
  cal_type: GaugeCalType;
  cal_type_label: string;
  cal_interval_days: number | null;
  last_cal_on: string | null;
  next_due_on: string | null;
  check_interval_days: number | null;
  last_check_on: string | null;
  next_check_due_on: string | null;
  due_on: string | null;
  days_left: number | null;
  cal_result: string;
  validity: GaugeValidity;
  validity_label: string;
  validity_reason: string;
  document: { id: number; full_number: string; title: string } | null;
  revision: string;
  needs_review: boolean;
  is_standard: boolean;
  borrowed_by: { id: number; name: string } | null;
  borrowed_at: string | null;
  due_back_on: string | null;
  borrow_overdue: boolean;
}
export interface GaugePoint {
  label: string;
  nominal: number;
  measured: number;
  tol: number;
  error?: number;
  result?: "pass" | "fail";
}
export interface GaugeEvent {
  id: number;
  kind: string;
  kind_label: string;
  on_date: string | null;
  result: string;
  result_label: string;
  cal_type: string;
  cal_type_label: string;
  vendor: string;
  cert_no: string;
  cert_url: string | null;
  cert_name: string;
  cost: number | null;
  points: GaugePoint[];
  standard_ids: number[];
  standards?: string[];
  photo_url: string | null;
  user: string;
  note: string;
  by: string;
  at: string | null;
}
export interface GaugeUseRow {
  id: number;
  record_type: string;
  record_id: number;
  label: string;
  link: string | null;
  machine: { id: number; serial: string } | null;
  document: string;
  used_on: string | null;
  status: "valid" | "warn" | "override";
  override_reason: string;
}
export interface GaugeDetail extends GaugeBrief {
  status_note: string;
  review_note: string;
  notes: string;
  borrow_note: string;
  created_by: string;
  created_at: string | null;
  events: GaugeEvent[];
  uses: GaugeUseRow[];
  affected: GaugeUseRow[];
  can_edit: boolean;
  can_borrow: boolean;
  can_return: boolean;
  expired_action: "block" | "warn";
}
export interface GaugeSettings {
  expired_action: "block" | "warn";
  due_soon_days: number;
  group_id: number | null;
  group_name?: string | null;
  borrow_days: number;
}
export interface GaugeImportResult {
  created: number;
  updated: number;
  rows: number;
  errors: { row: number; message: string }[];
}

// ---------------------------------------------------------------- P80 量測統計與製程能力（SPC）

export type SpcSource = "inspection" | "assembly" | "calibration" | "manual";
export type SpcRule = "r1" | "r2" | "r3" | "r4" | "r5" | "r6" | "r7" | "r8";

export interface SpcSettings {
  group_id: number | null;
  group?: { id: number; name: string } | null;
  cpk_target: number;
  min_points: number;
  rules: SpcRule[];
  weekly_digest: boolean;
  rule_labels?: Record<SpcRule, string>;
}

export interface SpcBrief {
  id: number;
  number: string;
  name: string;
  source: SpcSource;
  source_label: string;
  document: { id: number; full_number: string; title: string } | null;
  match_key: string;
  kind_filter: string;
  supplier: string;
  nominal: number | null;
  usl: number | null;
  lsl: number | null;
  unit: string;
  spec_text: string;
  subgroup_size: number;
  status: "active" | "paused";
  status_label: string;
  owner: { id: number; name: string } | null;
  cpk_target: number;
  cpk: number | null;
  ppk: number | null;
  count: number;
  enough: boolean;
  cpk_low: boolean;
  open_alarms: number;
  frozen: boolean;
  /** P81：管制計畫的特殊特性 */
  special?: SpecialMark;
}

export interface SpcPoint {
  key: string;
  label: string;
  date: string;
  values: number[];
  x: number;
  r: number | null;
  excluded: boolean;
  short: boolean;
  exclude_reason: string;
  supplier: string;
  gauge_id: number | null;
  gauge?: string;
  ref: string;
  link: string | null;
  point_id: number | null;
  rules: SpcRule[];
}

export interface SpcLimits {
  cl: number;
  ucl: number;
  lcl: number;
  r_cl: number;
  r_ucl: number;
  r_lcl: number;
  sigma: number;
  based_on: number;
  source: "auto" | "frozen";
  at: string | null;
  by: string | null;
}

export interface SpcCapability {
  count: number;
  mean: number | null;
  std: number | null;
  sigma_within: number | null;
  cp: number | null;
  cpk: number | null;
  pp: number | null;
  ppk: number | null;
  out_of_spec: number;
  out_rate: number | null;
  ppm: number | null;
  enough: boolean;
  min_points: number;
  min: number | null;
  max: number | null;
  target: number;
  low: boolean;
}

export interface SpcAlarm {
  id: number;
  characteristic: { id: number; number: string; name: string; unit: string };
  rule: SpcRule;
  rule_label: string;
  point_key: string;
  point_label: string;
  detected_on: string;
  value: number | null;
  status: "open" | "acknowledged" | "closed";
  status_label: string;
  note: string;
  by: string;
  acknowledged_at: string | null;
  created_at: string | null;
  quality_issue: { id: number; number: string; status: string } | null;
}

export interface SpcDetail extends SpcBrief {
  mode: "xbar_r" | "imr";
  n: number;
  limits: SpcLimits | null;
  capability: SpcCapability;
  histogram: { bins: { lo: number; hi: number; count: number }[]; curve: { x: number; y: number }[] };
  points: SpcPoint[];
  baseline_size: number;
  rules: SpcRule[];
  rule_labels: Record<SpcRule, string>;
  note: string;
  created_by: string;
  created_at: string | null;
  filters: { suppliers: string[]; gauges: { id: number; number: string; name: string }[] };
  alarms: SpcAlarm[];
  can_edit: boolean;
  can_handle: boolean;
  can_delete: boolean;
}

export interface SpcSuggestion {
  source: SpcSource;
  source_label: string;
  document: { id: number; full_number: string; title: string };
  match_key: string;
  label: string;
  spec_text: string;
  unit: string;
  count: number;
}

export interface SpcVendorItem {
  characteristic: { id: number; number: string; name: string };
  count: number;
  enough: boolean;
  cpk: number | null;
  ppk: number | null;
  target: number;
  low: boolean;
  out_of_spec: number;
}

export interface SpcVendor {
  supplier: string;
  vendor: { id: number; name: string; code: string } | null;
  items: SpcVendorItem[];
  cpk_items: number;
  cpk_low: number;
  worst_cpk: number | null;
}

export interface SpcDocLink {
  id: number;
  number: string;
  source: SpcSource;
  match_key: string;
  kind_filter: string;
  supplier: string;
  status: string;
}

export interface SpcImportResult {
  rows: { row: number; date: string | null; label: string; values: number[]; error: string }[];
  ok: number;
  errors: number;
  applied: boolean;
}

// ---------------------------------------------------------------- P81 管制計畫

export type SpecialMark = "" | "CC" | "SC";
export type CpPhase = "prototype" | "pre_launch" | "production";
export type CpSource = "inspection" | "assembly" | "calibration" | "fmea" | "manual";
export const CP_PHASES: Record<CpPhase, string> = { prototype: "試作", pre_launch: "量試", production: "量產" };
export const CP_SOURCES: Record<CpSource, string> = {
  inspection: "檢驗項目",
  assembly: "指導書量測項",
  calibration: "精度校正",
  fmea: "DFMEA",
  manual: "手動",
};

export interface CpRow {
  id?: number;
  seq?: number;
  process: string;
  characteristic: string;
  char_type: "product" | "process";
  special: SpecialMark;
  nominal: number | null;
  usl: number | null;
  lsl: number | null;
  unit: string;
  spec_text: string;
  spec?: string;
  variable?: boolean;
  method: string;
  gauge_id: number | null;
  gauge?: { id: number; number: string; name: string; validity: "valid" | "due_soon" | "invalid"; reason: string } | null;
  sample_size: string;
  frequency: string;
  control_method: string;
  reaction_plan: string;
  source: CpSource;
  source_label?: string;
  match_key: string;
  fmea_row_id: number | null;
  note: string;
}

export interface CpGap {
  level: "block" | "warn";
  kind: string;
  message: string;
  seq: number | null;
}

export interface CpBrief {
  id: number;
  number: string;
  rev: number;
  title: string;
  phase: CpPhase;
  phase_label: string;
  status: "draft" | "released" | "obsolete";
  status_label: string;
  document: { id: number; doc_number: string; full_number: string; title: string; doc_type: string; released_revision: string | null } | null;
  based_on_revision: string | null;
  stale: boolean;
  needs_review: boolean;
  review_reason: string;
  row_count: number;
  cc: number;
  sc: number;
  fmea: { id: number; number: string; title: string } | null;
  created_by: string;
  created_by_id: number | null;
  released_by: string;
  released_at: string | null;
  updated_at: string | null;
  blocking?: number;
  warnings?: number;
  coverage_pct?: number;
}

export interface ControlPlan extends CpBrief {
  team: string;
  note: string;
  fmea_id: number | null;
  rows: CpRow[];
  gaps: { items: CpGap[]; blocking: number; warnings: number; coverage_pct: number; covered: number; total: number };
  problems: string[];
  can_edit?: boolean;
}

export interface DocumentControlPlan {
  document: CpBrief["document"];
  applicable: boolean;
  released: ControlPlan | null;
  draft: ControlPlan | null;
  history: CpBrief[];
  fmeas: { id: number; number: string; title: string; status: string }[];
  can_edit: boolean;
}

export interface CpCandidates {
  fmea: {
    key: string;
    fmea: { id: number; number: string };
    item: string;
    failure_mode: string;
    effect: string;
    severity: number | null;
    ap: string;
    suggest: SpecialMark;
    high_risk: boolean;
    in_plan: boolean;
    row: Partial<CpRow>;
  }[];
  inspection: { key: string; balloon: string; characteristic: string; item_type: string; spec: string; in_plan: boolean; row: Partial<CpRow> }[];
  assembly: {
    key: string;
    wi: { id: number; number: string; kind: string; kind_label: string };
    step: number;
    step_title: string;
    label: string;
    kind: string;
    spec: string;
    in_plan: boolean;
    row: Partial<CpRow>;
  }[];
}

export type CpFmeaCoverage = Record<string, { id: number; number: string; rev: number; status: string; special: SpecialMark; document_id: number }[]>;

// ---------------------------------------------------------------- 控制器參數與精度補償（P83）

export type CncController = "fanuc" | "siemens" | "heidenhain" | "mitsubishi";
export const CNC_CONTROLLERS: { value: CncController; label: string }[] = [
  { value: "fanuc", label: "FANUC" },
  { value: "siemens", label: "Siemens 840D" },
  { value: "heidenhain", label: "Heidenhain" },
  { value: "mitsubishi", label: "三菱 M80／M800" },
];
export interface ParamTemplateItem {
  id?: number;
  param_no: string;
  axis: string;
  name: string;
  value: string;
  min_value: number | null;
  max_value: number | null;
  unit: string;
  critical: boolean;
  note?: string;
}
export interface ParamTemplateBrief {
  id: number;
  model: { id: number; number: string; title: string };
  controller: CncController;
  controller_label: string;
  controller_model: string;
  name: string;
  rev: number;
  note: string;
  item_count: number;
  critical_count: number;
  updated_by: string;
  updated_at: string;
}
export interface ParamTemplate extends ParamTemplateBrief {
  items: ParamTemplateItem[];
}
export interface CncParam {
  no: string;
  axis: string;
  value: string;
  name?: string;
}
export interface CompPoint {
  pos: number;
  value: number;
}
export interface CompTable {
  axis: string;
  kind: "pitch" | "backlash";
  kind_label?: string;
  ref_pos?: number | null;
  interval?: number | null;
  unit: string;
  points: CompPoint[];
  stats?: { count: number; min: number | null; max: number | null; span: number | null };
}
export type ParamCheckStatus = "ok" | "out_of_range" | "differ" | "missing";
export interface ParamCheckRow {
  no: string;
  axis: string;
  name: string;
  standard: string;
  min: number | null;
  max: number | null;
  unit: string;
  critical: boolean;
  value: string | null;
  status: ParamCheckStatus;
  status_label: string;
}
export interface ParamSetBrief {
  id: number;
  version: number;
  controller: CncController;
  controller_label: string;
  source: "manual" | "file" | "template" | "restore" | "calibration";
  source_label: string;
  reason: string;
  phase: "" | "before" | "after";
  phase_label: string;
  service_order: { id: number; number: string } | null;
  restored_from: number | null;
  file_name: string;
  file_size: number;
  has_file: boolean;
  param_count: number;
  comp_axes: string[];
  warning_count: number;
  template_rev: number | null;
  deviation_count: number;
  critical_count: number;
  created_by: string;
  created_at: string;
}
export interface ParamSet extends ParamSetBrief {
  params: CncParam[];
  comp: CompTable[];
  warnings: string[];
  check: ParamCheckRow[];
  template: { id: number; name: string; rev: number } | null;
}
export interface MachineParamsSummary {
  machine: { id: number; serial: string };
  current: ParamSetBrief | null;
  versions: ParamSetBrief[];
  templates: { id: number; controller: CncController; controller_label: string; name: string; rev: number }[];
  can_edit: boolean;
}
export interface ParamParsePreview {
  params: CncParam[];
  comp: CompTable[];
  warnings: string[];
  check: ParamCheckRow[];
  template: { id: number; name: string; rev: number } | null;
}
export interface ParamDiffRow {
  no: string;
  axis: string;
  old: string | null;
  new: string | null;
  change: "added" | "removed" | "changed";
  delta?: number | null;
}
export interface CompDiff {
  axis: string;
  kind: "pitch" | "backlash";
  kind_label: string;
  unit: string;
  points: { pos: number; old: number | null; new: number | null; delta: number | null }[];
  changed: number;
  max_delta: number | null;
}
export interface ParamDiff {
  params: ParamDiffRow[];
  comp: CompDiff[];
  summary: { added: number; removed: number; changed: number; comp_changed: number };
}
export interface ParamSetDiff extends ParamDiff {
  a: ParamSetBrief;
  b: ParamSetBrief;
}
export interface CalParams {
  before: ParamSetBrief | null;
  after: ParamSetBrief | null;
  diff: ParamDiff | null;
  after_check: ParamCheckRow[];
  required: boolean;
}

// ---------------------------------------------------------------- P84：多語對照與翻譯

export type DocLang = "zh-TW" | "en" | "zh-CN";
export type TargetLang = "en" | "zh-CN";
export const DOC_LANGS: Record<DocLang, string> = { "zh-TW": "繁體中文", en: "English", "zh-CN": "简体中文" };
export const TARGET_LANGS: TargetLang[] = ["en", "zh-CN"];
export type TermStatus = "" | "suggested" | "confirmed";
export const TERM_STATUS: Record<TermStatus, { label: string; color: string }> = {
  "": { label: "未翻譯", color: "default" },
  suggested: { label: "AI 建議", color: "warning" },
  confirmed: { label: "已確認", color: "success" },
};
export type TermCategory = "part" | "term" | "phrase" | "unit";
export interface GlossaryTerm {
  id: number;
  zh: string;
  en: string;
  zh_cn: string;
  en_status: TermStatus;
  cn_status: TermStatus;
  category: TermCategory;
  category_label: string;
  note: string;
  updated_by: string | null;
  updated_at: string | null;
}
export interface GlossaryList {
  items: GlossaryTerm[];
  categories: Record<TermCategory, string>;
  langs: Record<DocLang, string>;
}
export type TrKind = "document" | "item" | "part";
export type TrState = "confirmed" | "glossary" | "suggested" | "auto" | "missing";
export const TR_STATE: Record<TrState, { label: string; color: string }> = {
  confirmed: { label: "已確認", color: "success" },
  glossary: { label: "詞庫", color: "cyan" },
  suggested: { label: "AI 建議（未確認）", color: "warning" },
  auto: { label: "自動轉簡體", color: "blue" },
  missing: { label: "缺翻譯", color: "error" },
};
export interface TrRow {
  kind: TrKind;
  kind_label: string;
  id: number;
  number: string;
  zh: string;
  text: string;
  status: "" | "suggested" | "confirmed";
  source: string;
  state: TrState;
  state_label: string;
  effective: string;
  updated_by: string | null;
  updated_at: string | null;
}
export interface TrWorkbench {
  lang: TargetLang;
  scope: string;
  counts: Record<TrState, number>;
  total: number;
  rows: TrRow[];
  truncated: boolean;
}
export interface TrLangInfo {
  text: string;
  status: "" | "suggested" | "confirmed";
  source: string;
  state: TrState;
  state_label: string;
  effective: string;
  updated_by: string | null;
}
export interface TrObject {
  kind: TrKind;
  id: number;
  kind_label: string;
  number: string;
  zh: string;
  langs: Record<TargetLang, TrLangInfo>;
  shared: boolean;
}
export interface AiSuggestResult {
  saved: number;
  missing?: number;
  manual?: ManualPayload;
}

// ---------------------------------------------------------------- P87 滾齒凸輪設計案例庫

export type CamType = "lead" | "index";
export interface CamCase {
  id: number;
  number: string;
  title: string;
  cam_type: CamType;
  cam_type_label: string;
  axis: string;
  axis_label: string;
  status: string;
  status_label: string;
  verdict: "good" | "issue" | "unknown";
  verdict_label: string;
  summary: string;
  model: { id: number; number: string; title: string } | null;
  project: { id: number; code: string; name: string } | null;
  roller_part: { id: number; part_number: string; name: string; model_no: string } | null;
  created_by: string;
  updated_at: string | null;
  acc_over: boolean;
  checks: CamCheck[];
  issues?: { total: number; open: number };
  [field: string]: unknown;
}
export interface CamCheck {
  id: string;
  text: string;
  refs: { type: string; id: number; number: string; link: string }[];
  source: "ai" | "manual";
}
export interface CamReviewSource {
  n: number;
  type: string;
  type_label: string;
  id: number;
  number: string;
  title: string;
  link: string;
  is_open: boolean;
}
export interface CamReview {
  id: number;
  case_id: number;
  status: "draft" | "applied" | "dismissed";
  data: {
    summary: string;
    verdict: "good" | "issue" | "unknown";
    verdict_reason: string;
    key_issues: { issue: string; cause: string; countermeasure: string; refs: number[] }[];
    checks: { text: string; refs: number[] }[];
  };
  sources: CamReviewSource[];
  provider: string;
  model: string;
  applied: Record<string, unknown> | null;
  created_by: string;
  created_at: string | null;
  decided_by: string;
  decided_at: string | null;
}
export interface CamReviewRun {
  review: CamReview | null;
  manual: ManualPayload | null;
}
export interface CamChecklistItem {
  n: number;
  text: string;
  cases: { id: number; number: string; title: string; verdict: string; verdict_label: string }[];
  refs: { type: string; id: number; number: string; link: string }[];
  issue: boolean;
}
export interface CamChecklist {
  cases: { id: number; number: string; title: string; verdict: string; verdict_label: string }[];
  items: CamChecklistItem[];
  open_issues: { type: string; type_label: string; id: number; number: string; title: string; status_label: string; link: string; case: string }[];
  merged: { text: string; refs: number[] }[] | null;
  manual: ManualPayload | null;
  note: string;
}
export interface CamCaseLink {
  kind: "calc" | "document";
  ref_id: number;
  role: string;
  role_label?: string;
  number: string;
  title: string;
  tool?: string;
  tool_label?: string;
  ok?: boolean;
  link: string;
}
export interface CamCaseDetail extends CamCase {
  links: CamCaseLink[];
  calc_query: string;
}
export interface CamField {
  key: string;
  label: string;
  unit: string;
  type: "int" | "float" | "str";
}
export interface CamMeta {
  cam_types: Record<string, string>;
  axes: Record<string, string>;
  status: Record<string, string>;
  verdict: Record<string, string>;
  roles: Record<string, string>;
  fields: CamField[];
  weights: { key: string; label: string; weight: number }[];
}
export interface CamDiff {
  key: string;
  label: string;
  query: number;
  case: number;
  pct: number | null;
}
export interface CamSimilarRow extends CamCase {
  similarity: number;
  diffs: CamDiff[];
}
export interface CamSimilar {
  query: Record<string, number | string | null> | null;
  results: CamSimilarRow[];
  reason?: string;
}
export interface CamCompare {
  cases: CamCase[];
  rows: { key: string; label: string; unit: string; values: (string | number | null)[]; differs: boolean }[];
}
export interface CamRange {
  cam_type: CamType;
  label: string;
  count: number;
  good: number;
  issue: number;
  params: { key: string; label: string; unit: string; n: number; min: number; max: number; median: number }[];
}
export interface CamRelated {
  total: number;
  open: number;
  groups: {
    type: string;
    label: string;
    total: number;
    open: number;
    items: { id: number; number: string; title: string; status_label: string; is_open: boolean; date: string | null; link: string }[];
  }[];
}
export interface CamFromRuns {
  values: Record<string, number | string>;
  sources: Record<string, { run_id: number; number: string; tool: string }>;
  skipped: string[];
  links: { kind: "calc"; ref_id: number }[];
}

// ---------------------------------------------------------------- P89 線上系統更新與說明書

export type UpdateStatus = "validated" | "queued" | "running" | "succeeded" | "failed" | "rolled_back" | "cancelled";
export interface UpdateStep {
  name: string;
  state: "running" | "ok" | "failed";
  message: string;
  started_at?: string;
  finished_at?: string;
}
export interface SystemUpdateRow {
  id: number;
  source: "package" | "github";
  from_version: string;
  to_version: string;
  commit: string;
  package_name: string;
  sha256: string;
  size: number;
  has_images: boolean;
  notes: string;
  status: UpdateStatus;
  status_label: string;
  steps: UpdateStep[];
  error: string;
  notice_minutes: number;
  requested_by: string;
  created_at: string | null;
  queued_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  log?: string;
}
export interface UpdateAgent {
  online: boolean;
  heartbeat: string | null;
  version: string;
  error: string;
  hint: string;
}
export interface UpdateOverview {
  version: string;
  agent: UpdateAgent;
  current: SystemUpdateRow | null;
  last: SystemUpdateRow | null;
  history: SystemUpdateRow[];
  confirm_text: string;
  github_repo: string;
  max_mb: number;
}
export interface GithubRelease {
  tag: string;
  version: string;
  name: string;
  notes: string;
  published_at: string | null;
  prerelease: boolean;
  newer: boolean;
  asset: string | null;
  size: number | null;
  has_sha256: boolean;
}
export interface MaintenanceNotice {
  version: string;
  notice: { update_id: number; to_version: string; at: string | null; running: boolean; estimate_minutes: number } | null;
  trial: boolean; // P111 試用機
}
export const UPDATE_STEPS: Record<string, string> = {
  verify: "驗證更新包",
  backup: "完整備份",
  snapshot: "保留還原點",
  build: "套用新版並建置",
  switch: "重新啟動服務",
  health: "健康檢查",
  cleanup: "清理",
  rollback: "自動還原",
};
export const UPDATE_STATUS_COLOR: Record<UpdateStatus, string> = {
  validated: "blue",
  queued: "gold",
  running: "processing",
  succeeded: "green",
  failed: "red",
  rolled_back: "orange",
  cancelled: "default",
};

// P92 新進工程師訓練
export type TrainingItemType = "help" | "lesson" | "cam" | "document" | "task";
export const TRAINING_TYPES: Record<TrainingItemType, string> = {
  help: "說明文章",
  lesson: "設計經驗",
  cam: "凸輪案例",
  document: "規範與文件",
  task: "實作任務",
};
export const TRAINING_ITEM_STATE: Record<string, { label: string; color: string }> = {
  todo: { label: "未完成", color: "default" },
  submitted: { label: "待導師確認", color: "processing" },
  rejected: { label: "退回", color: "error" },
  done: { label: "已完成", color: "success" },
};
export interface TrainingQuestion {
  q: string;
  options: string[];
  answer: number;
  explain: string;
}
export interface TrainingPathItem {
  key?: string;
  type: TrainingItemType;
  ref_id: number | null;
  title: string;
  note: string;
  required: boolean;
}
export interface TrainingStage {
  key?: string;
  name: string;
  items: TrainingPathItem[];
  quiz: { pass_score: number; questions: TrainingQuestion[] };
}
export interface TrainingPath {
  id: number;
  name: string;
  description: string;
  audience: string;
  is_active: boolean;
  stage_count: number;
  item_count: number;
  question_count: number;
  active_enrollments: number;
  created_by: string;
  updated_at: string | null;
  stages?: TrainingStage[];
}
export interface TrainingSign {
  by: string;
  at: string;
  comment: string;
}
export interface TrainingItemView extends TrainingPathItem {
  key: string;
  type_label: string;
  state: "todo" | "submitted" | "rejected" | "done";
  auto?: boolean;
  at?: string;
  by?: string;
  reason?: string;
  memo: string;
  checked_by?: string;
  comment?: string;
  link: string;
}
export interface TrainingStageView {
  key: string;
  name: string;
  items: TrainingItemView[];
  quiz: { count: number; pass_score: number; tries: number; best: number | null; last: number | null; passed: boolean };
  ready: boolean;
  missing: string[];
  done: number;
  total: number;
  signoff: TrainingSign | null;
  pending: number;
}
export interface TrainingSummary {
  id: number;
  user: { id: number; display_name: string };
  path_id: number | null;
  path_name: string;
  mentor: { id: number; display_name: string } | null;
  manager: { id: number; display_name: string } | null;
  start_on: string;
  due_on: string | null;
  overdue: boolean;
  days_left: number | null;
  status: "active" | "completed" | "cancelled";
  status_label: string;
  percent: number;
  stages_signed: number;
  stage_count: number;
  current_stage: string;
  pending_confirm: number;
  ready_to_sign: number;
  quiz_avg: number | null;
  final_signoff: TrainingSign | null;
}
export interface TrainingEnrollment extends TrainingSummary {
  stages: TrainingStageView[];
  role: { trainee: boolean; mentor: boolean; manager: boolean };
  can_final: boolean;
  can_sign: boolean;
}
export interface TrainingSettings {
  manager_ids: number[];
  remind_days: number;
  default_pass_score: number;
  managers: { id: number; display_name: string }[];
}
export interface TrainingQuizDraft {
  id: number;
  path_id: number;
  stage_key: string;
  status: string;
  data: { questions: (TrainingQuestion & { refs: number[] })[] };
  sources: CamReviewSource[];
  provider: string;
  model: string;
  created_by: string;
}

// ---------------------------------------------------------------- P93 客戶詢價

export type InquiryStatus = "draft" | "evaluating" | "replied" | "won" | "lost" | "cancelled";
export type InquiryVerdict = "feasible" | "conditional" | "infeasible";
export type MatchState = "ok" | "tight" | "ng" | "unknown";
export const INQUIRY_STATUS: Record<InquiryStatus, { label: string; color: string }> = {
  draft: { label: "草稿", color: "default" },
  evaluating: { label: "評估中", color: "processing" },
  replied: { label: "已回覆", color: "blue" },
  won: { label: "接單", color: "green" },
  lost: { label: "未成交", color: "orange" },
  cancelled: { label: "已取消", color: "default" },
};
export const INQUIRY_VERDICT: Record<InquiryVerdict, { label: string; color: string }> = {
  feasible: { label: "可行", color: "green" },
  conditional: { label: "有條件可行", color: "gold" },
  infeasible: { label: "不可行", color: "red" },
};
export const MATCH_STATE: Record<MatchState, { label: string; color: string }> = {
  ok: { label: "符合", color: "green" },
  tight: { label: "勉強", color: "gold" },
  ng: { label: "不符", color: "red" },
  unknown: { label: "無資料", color: "default" },
};
export const PRODUCT_TYPES: Record<string, string> = { rotary4: "四軸轉台", rotary5: "五軸轉台", head: "搖擺頭", other: "其他" };
export interface InquiryItem {
  key: string;
  label: string;
  unit: string;
  value: number | null;
  criterion: ">=" | "<=" | "text";
  priority: "must" | "should";
  note: string;
}
export interface SpecKey {
  key: string;
  label: string;
  label_en: string;
  unit: string;
  criterion: ">=" | "<=";
}
export interface InquiryEvaluation {
  verdict?: InquiryVerdict | "";
  pack_id?: number | null;
  pack?: { id: number; number: string; title: string } | null;
  summary?: string;
  risks?: string[];
  questions?: string[];
  reply?: string;
  internal_note?: string;
  by?: string;
  at?: string;
}
export interface InquiryRow {
  id: number;
  number: string;
  title: string;
  customer: string;
  contact: string;
  product_type: string;
  product_label: string;
  quantity: number | null;
  reply_due: string | null;
  days_left: number | null;
  status: InquiryStatus;
  status_label: string;
  assignee: { id: number; name: string } | null;
  created_by: { id: number; name: string } | null;
  verdict: InquiryVerdict | null;
  item_count: number;
  project: { id: number; code: string; name: string } | null;
  created_at: string;
  submitted_at: string | null;
  replied_at: string | null;
}
export interface Inquiry extends InquiryRow {
  application: string;
  notes: string;
  items: InquiryItem[];
  lost_reason: string;
  documents: { id: number; number: string; title: string }[];
  evaluation: InquiryEvaluation | null;
  history: (InquiryEvaluation & { by: string; at: string })[];
  estimate: { id: number; number: string } | null;
  can: { edit: boolean; submit: boolean; evaluate: boolean; convert: boolean; reopen: boolean; cancel: boolean; delete: boolean; pdf: boolean };
}
export interface PackMatch {
  id: number;
  number: string;
  title: string;
  variant: string;
  type: string;
  model: string;
  rev: number | null;
  released: boolean;
  counts: Record<MatchState, number>;
  must_ng: number;
  fit: MatchState;
  median_margin: number | null;
  details: { i: number; state: MatchState | null; value: number | null; margin: number | null }[];
}
export interface CamRange {
  i: number;
  label: string;
  unit: string;
  value: number;
  n: number;
  min: number | null;
  max: number | null;
  within: boolean | null;
}
export interface CamHit {
  id: number;
  number: string;
  title: string;
  axis: string;
  verdict: string;
  summary: string;
  met: number;
  checked: number;
  model: string;
}
export interface InquiryMatch {
  margin_tight: number;
  items: InquiryItem[];
  packs: PackMatch[];
  cam: { case_count: number; ranges: CamRange[]; out_of_range: string[]; cases: CamHit[]; issues: CamHit[] };
  lessons: { id: number; number: string; title: string; severity: string; problem: string; recommendation: string }[];
  similar: { id: number; number: string; title: string; customer: string; status: InquiryStatus; verdict: InquiryVerdict | null; project: string | null; common: number; diff: number }[];
}
export interface InquiryStats {
  total: number;
  by_status: Record<InquiryStatus, number>;
  win_rate: number | null;
  avg_reply_days: number | null;
  verdicts: Record<InquiryVerdict, number>;
  overdue: number;
}
export interface InquiryAiDraft {
  id: number;
  inquiry_id: number;
  status: "draft" | "applied" | "dismissed";
  data: {
    verdict: InquiryVerdict | "";
    pack: { id: number; number: string; title: string } | null;
    summary: string;
    risks: { text: string; refs: number[] }[];
    questions: string[];
    reply: string;
  };
  sources: { n: number; type: string; type_label: string; number: string; title: string; link: string }[];
  provider: string;
  model: string;
  created_by: string;
  created_at: string;
}


// ---------------------------------------------------------------- 出貨精度檢驗（P97）

export type PrecisionGroup = "index" | "geometry" | "backlash" | "run";
export type PrecisionKind = "iso230" | "value" | "readings" | "temp" | "stiffness";
export type PrecisionStatus = "draft" | "completed" | "approved" | "cancelled";
export type PrecisionResult = "" | "pass" | "fail" | "deviation";
export const PRECISION_GROUPS: Record<PrecisionGroup, string> = { index: "分度精度", geometry: "幾何精度", backlash: "背隙與剛性", run: "運轉測試" };
export const PRECISION_KINDS: Record<PrecisionKind, string> = {
  iso230: "ISO 230-2 定位與重複精度",
  value: "單一量測值",
  readings: "多點讀值",
  temp: "溫升",
  stiffness: "扭轉剛性",
};
export const PRECISION_READ_MODES: Record<string, string> = { tir: "TIR（最大−最小）", absmax: "最大絕對值", max: "最大值" };
export const PRECISION_STATUS: Record<PrecisionStatus, { label: string; color: string }> = {
  draft: { label: "量測中", color: "processing" },
  completed: { label: "待核准", color: "warning" },
  approved: { label: "已核准", color: "success" },
  cancelled: { label: "已作廢", color: "default" },
};
export const PRECISION_RESULT: Record<string, { label: string; color: string }> = {
  pass: { label: "合格", color: "green" },
  fail: { label: "不合格", color: "red" },
  deviation: { label: "特採", color: "orange" },
};
export interface PrecisionIsoGrid {
  targets: number[];
  up: (number | null)[][];
  down: (number | null)[][];
}
export interface PrecisionParams {
  targets?: number[];
  runs?: number;
  unit?: "arcsec" | "deg" | "mdeg";
  mode?: "tir" | "absmax" | "max";
  points?: number;
  sensors?: string[];
  window?: number;
  stable?: number;
  disp_unit?: "arcmin" | "arcsec";
}
export interface PrecisionItemBase {
  id?: number;
  seq?: number;
  group: PrecisionGroup;
  name: string;
  method: string;
  standard: string;
  unit: string;
  kind: PrecisionKind;
  spec_max: number | null;
  spec_min: number | null;
  spec_a: number | null;
  spec_r: number | null;
  spec_b: number | null;
  required: boolean;
  params: PrecisionParams;
}
export interface PrecisionTemplate {
  model: { id: number; doc_number: string; title: string };
  exists: boolean;
  name: string;
  description: string;
  environment: string;
  rev: number;
  updated_by: string | null;
  updated_at: string | null;
  items: PrecisionItemBase[];
  tests: number;
}
export interface PrecisionIsoResults {
  a: number; r: number; b: number; e: number; m: number;
  a_up: number; a_down: number; r_up: number; r_down: number;
  targets: number[]; mean_up: number[]; mean_down: number[]; s_up: number[]; s_down: number[];
  runs: number;
  checks: { a: string; r: string; b: string };
}
export interface PrecisionTestItem extends PrecisionItemBase {
  id: number;
  group_label: string;
  kind_label: string;
  template_spec: Partial<Record<"spec_max" | "spec_min" | "spec_a" | "spec_r" | "spec_b", number | null>>;
  overridden: boolean;
  loosened: string[];
  override_reason: string;
  na: boolean;
  data: {
    grid?: PrecisionIsoGrid;
    source?: string;
    value?: number | null;
    values?: number[];
    rows?: (number | null)[][];
    ambient?: number | null;
    pairs?: number[][];
  };
  results: (Partial<PrecisionIsoResults> & {
    value?: number;
    filled?: number;
    total?: number;
    count?: number;
    short?: number;
    stable?: boolean;
    r2?: number;
    error?: string;
    sensors?: { name: string; rise: number; max: number; drift: number | null; stable: boolean }[];
  }) | null;
  judge: "" | "pass" | "fail";
  spec_text: string;
  measured_text: string;
  photo_key: string | null;
  measured_by: string | null;
  measured_at: string | null;
}
export interface PrecisionTestBrief {
  id: number;
  number: string;
  status: PrecisionStatus;
  status_label: string;
  result: PrecisionResult;
  result_label: string;
  comp_job_id?: number | null;
  machine: { id: number; serial: string; customer: string; model: { id: number; doc_number: string; title: string } | null };
  tested_on: string | null;
  progress: { done: number; total: number; fail: number };
  approved_by: { id: number; display_name: string } | null;
  approved_at: string | null;
  created_at: string | null;
}
export interface PrecisionTest extends PrecisionTestBrief {
  template_rev: number;
  template_now: number | null;
  ambient_temp: number | null;
  gauge_ids: number[];
  gauges: { id: number; number: string; name: string; model_no: string; serial_no: string; next_due_on: string | null; expired: boolean }[];
  note: string;
  deviation_note: string;
  cancel_reason: string;
  tested_by: { id: number; display_name: string } | null;
  completed_at: string | null;
  created_by: { id: number; display_name: string } | null;
  lang: DocLang;
  lang_label: string;
  items: PrecisionTestItem[];
  problems: string[];
  can_edit?: boolean;
  can_approve?: boolean;
  comp_job?: { id: number; number: string; status: CompStatus } | null; // P98 再驗單
  comp_jobs?: { id: number; number: string; status: CompStatus }[];
}
export interface MachinePrecision {
  has_template: boolean;
  tests: PrecisionTestBrief[];
}

// ---------------------------------------------------------------- 分度補償（P98）

export type CompController = "fanuc" | "siemens" | "heidenhain" | "mitsubishi";
export type CompStatus = "draft" | "written" | "verified" | "cancelled";
export const COMP_STATUS: Record<CompStatus, { label: string; color: string }> = {
  draft: { label: "草稿", color: "default" },
  written: { label: "已寫入參數", color: "processing" },
  verified: { label: "已再驗", color: "success" },
  cancelled: { label: "已作廢", color: "default" },
};
export const COMP_CONTROLLERS: Record<CompController, string> = {
  fanuc: "FANUC",
  siemens: "Siemens 840D",
  heidenhain: "Heidenhain",
  mitsubishi: "三菱 M80／M800",
};
export interface CompSettings {
  interval: number;
  rotary: boolean;
  ref_angle: number;
  unit_deg: number;
  fanuc_limit: number;
  fanuc_start: number;
  mit_group: number;
  mit_start: number;
  hh_mp_index: number;
  backlash: boolean;
  stack: boolean;
  axes: Record<CompController, string>;
}
export interface CompEval {
  a: number; r: number; b: number; e: number; m: number;
  mean_up: number[]; mean_down: number[]; s_up: number[]; s_down: number[];
  targets?: number[];
}
export interface IcPoint {
  pos: number;
  correction: number;
  existing: number;
  total: number;
}
export interface CompCtrlValues {
  values: number[];
  applied: number[];
  backlash: number | null;
  mag?: number;
}
export interface CompResult {
  targets: number[];
  before: CompEval;
  predicted: CompEval;
  error: number[];
  reversal: number[];
  reversal_mean: number;
  points: IcPoint[];
  backlash: { measured: number; existing: number | null; total: number | null } | null;
  stacked: boolean;
  controllers: Record<CompController, CompCtrlValues>;
  warnings: string[];
}
export interface CompOutput {
  files: { name: string; text: string }[];
  params: { no: string; axis: string; value: string }[];
  check: { ok: boolean; message: string };
}
export interface CompPreview {
  settings: CompSettings;
  result: CompResult;
  outputs: Record<CompController, CompOutput>;
  controller: CompController;
  current: { version: number; controller: string } | null;
  spec: { a: number | null; r: number | null; b: number | null };
  unit: string;
  source: { test_id: number; number: string; item_id: number; name: string };
}
export interface CompJobBrief {
  id: number;
  number: string;
  status: CompStatus;
  status_label: string;
  machine: { id: number; serial: string; customer: string };
  controller: CompController;
  controller_label: string;
  axis: string;
  source_test: { id: number; number: string } | null;
  before: { a: number; r: number; b: number };
  predicted: { a: number; r: number; b: number };
  param_set_version: number | null;
  created_by: string | null;
  created_at: string | null;
}
export interface CompJob extends CompJobBrief {
  settings: CompSettings;
  table: { points: IcPoint[]; backlash: CompResult["backlash"]; controllers: Record<CompController, CompCtrlValues>; stacked: boolean };
  result: Pick<CompResult, "targets" | "before" | "predicted" | "error" | "reversal" | "reversal_mean" | "warnings">;
  source: { spec: { a: number | null; r: number | null; b: number | null }; unit: string; current: { version: number; controller: string } | null };
  files: { name: string; text: string }[];
  check: { ok: boolean; message: string };
  after: { test: { id: number; number: string; status: PrecisionStatus }; result: CompEval | null } | null;
  verify_test: { id: number; number: string; status: PrecisionStatus } | null;
  note: string;
  cancel_reason: string;
  written_by: string | null;
  written_at: string | null;
  can_edit: boolean;
}

// ---------------------------------------------------------------- 滾齒凸輪預壓調整（P99）

export type PreloadItemKey = "backlash" | "start_torque" | "stiffness" | "bearing_torque" | "temp_rise";
export const PRELOAD_ITEMS: Record<PreloadItemKey, { label: string; unit: string; limits: ("min" | "max" | "spread")[] }> = {
  backlash: { label: "各位置背隙", unit: "″", limits: ["max", "spread"] },
  start_torque: { label: "輸入軸啟動扭矩", unit: "N·cm", limits: ["min", "max", "spread"] },
  stiffness: { label: "輸出軸扭轉剛性", unit: "N·m/arcmin", limits: ["min"] },
  bearing_torque: { label: "軸承摩擦扭矩", unit: "N·m", limits: ["min", "max"] },
  temp_rise: { label: "試運轉溫升", unit: "°C", limits: ["max"] },
};
export type PreloadStatus = "open" | "accepted" | "cancelled";
export const PRELOAD_STATUS: Record<PreloadStatus, { label: string; color: string }> = {
  open: { label: "調整中", color: "processing" },
  accepted: { label: "已接受", color: "success" },
  cancelled: { label: "已作廢", color: "default" },
};
export const PRELOAD_JUDGE: Record<string, { label: string; color: string }> = {
  pass: { label: "合格", color: "success" },
  fail: { label: "不合格", color: "error" },
  incomplete: { label: "未完成", color: "warning" },
};
export interface PreloadGeometry {
  R: number;
  alpha: number;
  ecc: number;
  scale_deg: number;
  indicator_r: number;
  axial_coef: number | null;
  target_ratio: number;
}
export interface PreloadItemSpec {
  enabled: boolean;
  required: boolean;
  min?: number | null;
  max?: number | null;
  spread?: number | null;
}
export interface PreloadSpecData {
  geometry: PreloadGeometry;
  positions: number;
  items: Record<PreloadItemKey, PreloadItemSpec>;
  note: string;
  rev?: number;
}
export interface PreloadHistoryCoef {
  n_backlash: number;
  n_torque: number;
  backlash: { per_mm: number; axial: number | null; r2: number; n: number; used: boolean } | null;
  torque: { per_mm: number; axial: number | null; r2: number; n: number; used: boolean } | null;
}
export interface PreloadSpecOut {
  model: { id: number; doc_number: string; title: string };
  spec: PreloadSpecData | null;
  theory_coef: number | null;
  updated_by: string | null;
  updated_at: string | null;
  history: PreloadHistoryCoef | null;
}
export interface PreloadRoundData {
  backlash_um: (number | null)[];
  torque: (number | null)[];
  stiffness: number[][];
  bearing_torque: number | null;
  temp: { start: number | null; end: number | null; minutes: number | null };
}
export interface PreloadStat {
  values?: (number | null)[];
  max?: number;
  min?: number;
  mean?: number;
  range?: number;
  value?: number;
  r2?: number;
  judge: string;
}
export type PreloadResults = Partial<Record<PreloadItemKey, PreloadStat>> & { _missing?: string[] };
export interface PreloadSuggestion {
  source: "theory" | "history";
  k_theory: number;
  k_used: number;
  k_torque: number | null;
  history: { n: number; r2: number | null };
  action: "tighten" | "loosen" | "keep" | "";
  da: number | null;
  angle: number | null;
  divisions: number | null;
  axial_pos: number | null;
  predicted: { backlash_mean?: number; torque_mean?: number };
  warnings: string[];
}
export interface PreloadRound {
  seq: number;
  ecc_angle: number | null;
  axial_pos: number | null;
  data: PreloadRoundData;
  results: PreloadResults;
  judge: string;
  judge_label: string;
  suggestion: PreloadSuggestion | null;
  note: string;
  photo_url: string | null;
  by: string | null;
  at: string | null;
}
export interface PreloadFinal {
  seq: number;
  ecc_angle: number | null;
  axial_pos: number | null;
  backlash_max: number | null;
  backlash_mean: number | null;
  torque_mean: number | null;
  torque_max: number | null;
}
export interface PreloadBrief {
  id: number;
  number: string;
  kind: "assembly" | "service";
  kind_label: string;
  status: PreloadStatus;
  status_label: string;
  result: "" | "pass" | "deviation";
  result_label: string;
  machine: { id: number; serial: string; customer: string };
  model_document_id: number | null;
  rounds: number;
  last_judge: string;
  final: PreloadFinal | null;
  assembly_record_id: number | null;
  service_order_id: number | null;
  created_by: string | null;
  created_at: string | null;
  accepted_at: string | null;
}
export interface PreloadRecord extends PreloadBrief {
  spec: PreloadSpecData;
  theory_coef: number;
  history_coef: PreloadHistoryCoef | null;
  rounds_detail: PreloadRound[];
  deviation_note: string;
  note: string;
  cancel_reason: string;
  accepted_by: string | null;
  assembly: { id: number; number: string; step_seq: number } | null;
  service_order: { id: number; number: string } | null;
  machine_history: PreloadBrief[];
  can_edit: boolean;
  can_reopen: boolean;
  can_approve: boolean;
}
export interface PreloadPreview {
  ecc_angle: number | null;
  axial_pos: number | null;
  data: PreloadRoundData;
  results: PreloadResults;
  judge: string;
  suggestion: PreloadSuggestion | null;
}
export interface PreloadStats {
  count: number;
  assembly: number;
  service: number;
  deviation: number;
  avg_rounds: number | null;
  ecc_angles: number[];
  backlash_max: number[];
  torque_mean: number[];
  theory_coef: number | null;
  history: PreloadHistoryCoef;
}

// ---------------------------------------------------------------- 夾緊與剎車扭矩測試（P100）

export type ClampItemKey = "holding" | "shift" | "timing" | "leak" | "cycles";
export type ClampType = "hydraulic" | "pneumatic" | "spring" | "electromagnetic";
export const CLAMP_ITEMS: Record<ClampItemKey, string> = {
  holding: "保持扭矩",
  shift: "夾緊角度偏移",
  timing: "夾緊／釋放動作時間",
  leak: "壓力與洩漏",
  cycles: "耐久動作",
};
export const CLAMP_TYPES: Record<ClampType, string> = {
  hydraulic: "液壓夾緊",
  pneumatic: "氣壓夾緊",
  spring: "彈簧夾緊（油壓釋放）",
  electromagnetic: "電磁剎車",
};
// 各項容許值：key → [中文, 單位]
export const CLAMP_LIMITS: Record<ClampItemKey, Record<string, [string, string]>> = {
  holding: { min: ["保持扭矩下限", "N·m"], sf_min: ["安全係數下限", ""], threshold: ["滑動門檻", "″"] },
  shift: { max: ["角度偏移上限", "″"] },
  timing: { clamp_max: ["夾緊時間上限", "ms"], release_max: ["釋放時間上限", "ms"], count: ["量測次數", "次"] },
  leak: { hold_min: ["保壓時間", "min"], drop_max: ["壓降上限", "MPa"], p_min: ["供給壓力下限", "MPa"], p_max: ["供給壓力上限", "MPa"] },
  cycles: { count_min: ["動作次數下限", "次"], decay_max: ["保持扭矩衰退上限", "%"] },
};
export const CLAMP_STATUS: Record<string, { label: string; color: string }> = {
  open: { label: "測試中", color: "processing" },
  accepted: { label: "已接受", color: "success" },
  cancelled: { label: "已作廢", color: "default" },
};
export const CLAMP_JUDGE = PRELOAD_JUDGE;
export type ClampItemSpec = { enabled: boolean; required: boolean } & Record<string, number | boolean | null>;
export interface Clamper {
  key: string;
  name: string;
  axis: string;
  type: ClampType;
  design_torque: number | null;
  pressure: number | null;
  indicator_r: number;
  calc: { id: number; number: string } | null;
  items: Record<ClampItemKey, ClampItemSpec>;
}
export interface ClampSpecOut {
  model: { id: number; doc_number: string; title: string };
  spec: { clampers: Clamper[]; note: string; rev: number } | null;
  updated_by: string | null;
  updated_at: string | null;
}
export interface ClampData {
  unit: "um" | "sec";
  holding: number[][];
  shift: number[];
  timing: { clamp: number[]; release: number[] };
  leak: { supply: number | null; p_start: number | null; p_end: number | null; minutes: number | null };
  cycles: { count: number | null; holding_after: number | null };
}
export interface ClampHolding {
  curve: number[][];
  slip_torque: number;
  slipped: boolean;
  max_torque: number;
  stiffness: number | null;
  threshold: number;
  min: number | null;
  sf: number | null;
  judge: string;
  notes: string[];
}
export interface ClampTiming {
  mean: number;
  max: number;
  range: number;
  count: number;
}
export interface ClampResults {
  holding?: ClampHolding;
  shift?: { values: number[]; max: number; judge: string };
  timing?: { clamp?: ClampTiming; release?: ClampTiming; judge: string };
  leak?: { supply: number | null; drop: number; minutes: number; per_min: number | null; judge: string };
  cycles?: { count: number; holding_after: number | null; decay: number | null; judge: string };
  _missing?: string[];
}
export interface ClampItem {
  clamper: Clamper;
  type_label: string;
  data: ClampData | null;
  results: ClampResults | null;
  judge: string;
  judge_label: string;
  note: string;
  photo_url: string | null;
  by: string | null;
  at: string | null;
}
export interface ClampBrief {
  id: number;
  number: string;
  kind: "assembly" | "ship" | "service";
  kind_label: string;
  status: string;
  status_label: string;
  result: string;
  result_label: string;
  machine: { id: number; serial: string; customer: string };
  model_document_id: number | null;
  judge: string;
  judge_label: string;
  summary: string;
  holding: Record<string, number>;
  measured: number;
  clampers: number;
  assembly_record_id: number | null;
  service_order_id: number | null;
  created_by: string | null;
  created_at: string | null;
  accepted_at: string | null;
}
export interface ClampDecay {
  key: string;
  name: string;
  base: number | null;
  base_number: string;
  now: number | null;
  decay: number | null;
}
export interface ClampTest extends ClampBrief {
  spec: { clampers: Clamper[]; note: string; rev: number };
  items: ClampItem[];
  missing: string[];
  deviation_note: string;
  note: string;
  cancel_reason: string;
  accepted_by: string | null;
  assembly: { id: number; number: string; step_seq: number } | null;
  service_order: { id: number; number: string } | null;
  machine_history: ClampBrief[];
  decay: ClampDecay[];
  can_edit: boolean;
  can_reopen: boolean;
  can_approve: boolean;
}
export interface ClampPreview {
  key: string;
  data: ClampData;
  results: ClampResults;
  judge: string;
}
export interface ClampStatClamper {
  key: string;
  name: string;
  type_label: string;
  design_torque: number | null;
  count: number;
  fail: number;
  fail_rate: number | null;
  holding: number[];
  sf: number[];
  clamp_ms: number[];
  release_ms: number[];
}
export interface ClampStats {
  count: number;
  deviation: number;
  service: number;
  clampers: ClampStatClamper[];
}

// ---------------------------------------------------------------- 潤滑與油品管理（P101）

export const LUBE_CATEGORIES: Record<string, string> = { oil: "潤滑油", gear: "齒輪油", grease: "油脂", hydraulic: "油壓油" };
export const LUBE_BASES: Record<string, string> = { mineral: "礦物油", pao: "合成油（PAO）", ester: "酯類合成油" };
export const LUBE_NLGI = ["000", "00", "0", "1", "2", "3", "4", "5", "6"];
export const LUBE_PARTS: Record<string, string> = { cambox: "凸輪箱", bearing: "主軸承", roller: "滾子", clamp: "夾緊油壓", other: "其他" };
export const LUBE_METHODS: Record<string, string> = { bath: "油浴", nipple: "注油嘴", oilair: "油氣", unit: "油壓單元" };
export const LUBE_UNITS = ["L", "cc", "g", "kg"];
export const LUBE_ACTIONS: Record<string, string> = { filled: "加注", changed: "換油", topped: "補油", checked: "只檢查" };
export type LubeCheckKey = "appearance" | "contamination" | "viscosity" | "leak";
export const LUBE_CHECKS: Record<LubeCheckKey, string> = { appearance: "外觀與油位", contamination: "污染與金屬粉", viscosity: "黏度變化", leak: "漏油" };
export const LUBE_COLORS: Record<string, string> = { normal: "正常", dark: "變深", milky: "乳化" };
export const LUBE_LEVELS: Record<string, string> = { ok: "正常", low: "偏低", high: "偏高" };
export const LUBE_METAL: Record<string, string> = { none: "無", slight: "少量", much: "多量" };
export const LUBE_STATUS: Record<string, { label: string; color: string }> = {
  open: { label: "填寫中", color: "processing" },
  accepted: { label: "已接受", color: "success" },
  cancelled: { label: "已作廢", color: "default" },
};
export const LUBE_JUDGE = PRELOAD_JUDGE;
export const LUBE_DUE: Record<string, { label: string; color: string }> = {
  ok: { label: "正常", color: "success" },
  due_soon: { label: "快到期", color: "warning" },
  overdue: { label: "已逾期", color: "error" },
  none: { label: "未出貨", color: "default" },
};
export interface LubeOil {
  id: number;
  code: string;
  name: string;
  category: string;
  category_label: string;
  vg: number | null;
  nlgi: string;
  base: string;
  base_label: string;
  nu40: number | null;
  nu100: number | null;
  maker: string;
  model: string;
  alternates: number[];
  alternate_names: string[];
  active: boolean;
  note: string;
  label: string;
}
export type LubeCheckSpec = { enabled: boolean; required: boolean; iso_max?: string; metal_max?: string; change_max?: number };
export interface LubePoint {
  key: string;
  name: string;
  part: string;
  oil_id: number | null;
  method: string;
  qty: number | null;
  unit: string;
  level: string;
  months: number | null;
  hours: number | null;
  break_in: number | null;
  fill_required: boolean;
  checks: Record<LubeCheckKey, LubeCheckSpec>;
  oil?: LubeOil | null;
}
export interface LubeSpecData {
  points: LubePoint[];
  hours_per_day: number;
  note: string;
  rev?: number;
}
export interface LubeSpecOut {
  model: { id: number; doc_number: string; title: string };
  spec: LubeSpecData | null;
  updated_by: string | null;
  updated_at: string | null;
}
export interface LubeData {
  color?: string;
  level?: string;
  iso?: string;
  metal?: string;
  nu40?: number;
  leak?: boolean;
  leak_where?: string;
  seal?: string;
}
export interface LubeResults {
  fill?: { judge: string; notes: string[]; oil?: string; match?: "spec" | "alternate" | "other"; qty?: number };
  appearance?: { color?: string; level?: string; judge: string; notes: string[] };
  contamination?: { iso?: string; metal?: string; iso_max?: string; judge: string; notes: string[] };
  viscosity?: { nu40: number; ref: number | null; change?: number; judge: string; notes: string[] };
  leak?: { leak: boolean; where: string; seal: string; judge: string };
  _missing?: string[];
}
export interface LubeItem {
  point: LubePoint;
  part_label: string;
  method_label: string;
  action: string;
  action_label: string;
  oil_id: number | null;
  oil: string;
  lot: string;
  qty: number | null;
  data: LubeData | null;
  results: LubeResults | null;
  judge: string;
  judge_label: string;
  note: string;
  photo_url: string | null;
  by: string | null;
  at: string | null;
}
export interface LubeBrief {
  id: number;
  number: string;
  kind: "assembly" | "ship" | "change" | "service";
  kind_label: string;
  status: string;
  status_label: string;
  result: string;
  result_label: string;
  machine: { id: number; serial: string; customer: string };
  model_document_id: number | null;
  judge: string;
  judge_label: string;
  summary: string;
  run_hours: number | null;
  done_on: string | null;
  measured: number;
  points: number;
  assembly_record_id: number | null;
  service_order_id: number | null;
  created_by: string | null;
  created_at: string | null;
  accepted_at: string | null;
}
export interface LubeCompare {
  key: string;
  name: string;
  prev_number: string | null;
  prev_hours: number | null;
  prev_nu40: number | null;
  nu40: number | null;
  ref_nu40: number | null;
  prev_iso: string | null;
  iso: string | null;
  leak: boolean | null;
}
export interface LubeRecord extends LubeBrief {
  spec: LubeSpecData;
  items: LubeItem[];
  missing: string[];
  deviation_note: string;
  note: string;
  cancel_reason: string;
  accepted_by: string | null;
  assembly: { id: number; number: string; step_seq: number } | null;
  service_order: { id: number; number: string } | null;
  compare: LubeCompare[];
  oils: LubeOil[];
  can_edit: boolean;
  can_reopen: boolean;
  can_approve: boolean;
}
export interface LubePreview {
  key: string;
  action: string;
  oil_id: number | null;
  qty: number | null;
  data: LubeData;
  results: LubeResults;
  judge: string;
}
export interface LubeDue {
  key: string;
  name: string;
  part: string;
  part_label: string;
  oil: string;
  qty: number;
  unit: string;
  months: number | null;
  hours: number | null;
  base_date: string | null;
  base_hours: number | null;
  base_record: string | null;
  due_date: string | null;
  due_hours: number | null;
  by: "time" | "hours" | null;
  est_hours: number | null;
  state: string;
  days: number | null;
  first_change?: boolean;
  machine?: { id: number; serial: string; customer: string };
}
export interface LubeMachine {
  items: LubeBrief[];
  has_spec: boolean;
  model_document_id: number | null;
  due: LubeDue[];
  shipped: boolean;
}
export interface LubeStatPoint {
  key: string;
  name: string;
  part_label: string;
  count: number;
  fail: number;
  fail_rate: number | null;
  viscosity_change: number[];
  iso6: number[];
  leaks: number;
  intervals: number[];
  hours: number | null;
}
export interface LubeStats {
  count: number;
  service: number;
  change: number;
  deviation: number;
  points: LubeStatPoint[];
}

// ---------------------------------------------------------------- P106 工作行事曆、加班規劃、週報

export type LeavePart = "full" | "am" | "pm";
export const LEAVE_PART: Record<LeavePart, string> = { full: "全天", am: "上午", pm: "下午" };
export interface CalendarException {
  day: string;
  kind: "holiday" | "workday";
  name: string;
}
export interface WorkCalendar {
  days: CalendarException[];
  leave: { id: number; day: string; part: LeavePart; user: { id: number; display_name: string } }[];
  years: number[];
  is_manager: boolean;
  can_edit_calendar: boolean;
}
export interface CalendarImport {
  years: number[];
  days: CalendarException[];
  warnings: string[];
  saved: boolean;
}

export type OvertimeStatus = "pending" | "approved" | "rejected" | "cancelled";
export const OVERTIME_STATUS: Record<OvertimeStatus, { label: string; color: string }> = {
  pending: { label: "待核准", color: "orange" },
  approved: { label: "已核准", color: "green" },
  rejected: { label: "已退回", color: "red" },
  cancelled: { label: "已取消", color: "default" },
};
export interface Overtime {
  id: number;
  user: { id: number; display_name: string };
  date: string;
  start: string;
  end: string;
  next_day: boolean;
  break_minutes: number;
  hours: number;
  project: { id: number; code: string; name: string } | null;
  task: { id: number; title: string } | null;
  content: string;
  status: OvertimeStatus;
  decided_by: string | null;
  decided_at: string | null;
  reject_reason: string;
  can_edit: boolean;
  can_decide: boolean;
}
export interface OvertimeMonth {
  items: Overtime[];
  /** 所有月份的待核准 */
  pending: Overtime[];
  totals: { user: { id: number; display_name: string }; count: number; approved: number; pending: number }[];
  is_manager: boolean;
  can_decide: boolean;
}

export interface WeeklyBrief {
  id: number;
  title: string;
  user_id: number | null;
  period_start: string;
  cutoff: string;
  generated_at: string;
  /** 截止後一小時以上才產生 */
  late: boolean;
  automatic: boolean;
  status: "draft" | "final";
  finalized_by: string | null;
  finalized_at: string | null;
  can_note: boolean;
  can_finalize: boolean;
  can_regenerate: boolean;
}
export interface WeeklyItem {
  kind: "task" | "deliverable";
  id: number;
  title: string;
  stage: string;
  status: TaskStatus;
  progress: number;
  project: string;
  project_id: number | null;
  owner: string;
  start_date: string | null;
  due_date: string | null;
  done_on: string | null;
  overdue_days: number;
  blocked: string;
  late: boolean;
}
export interface WeeklyProject {
  id: number;
  code: string;
  name: string;
  owner: string;
  progress: number | null;
  before: number | null;
  done: number;
  total: number;
  stage: string;
  expected_end: string | null;
  overdue: number;
  blocked: number;
}
export interface WeeklyReport extends WeeklyBrief {
  note: string;
  manager_note: string;
  data: Record<"completed" | "overdue" | "blocked" | "ongoing" | "next", WeeklyItem[]> & {
    released: { id: number; number: string; title: string; revision: string; project: string; by: string; on: string }[];
    released_total: number;
    projects: WeeklyProject[];
    overtime: { name: string; hours: number }[];
  };
}
export interface WeeklyConfig {
  enabled: boolean;
  weekday: number;
  time: string;
}
export interface WeeklyList {
  items: WeeklyBrief[];
  is_manager: boolean;
  can_manage: boolean;
  config: WeeklyConfig;
}
