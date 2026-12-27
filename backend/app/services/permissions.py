"""職務權限（P104）：每個職務（群組）對各模組設定不可看／可看／可編輯／可管理。

規則：
- 管理員不受限制。
- 一人有多個職務時，每個模組取最高等級。
- 沒有任何模組權限的群組只用於審核流程，不算職務；一個職務都沒有的人是「待設定職務」，只能使用我的帳號。
- 職務只會收緊，不會放寬現有角色（檢視者就算職務給「可編輯」，原本不能做的事仍然不能做）。

檢查集中在 deps.get_current_user：依 API 所在的程式檔（ROUTER_MODULE）與路徑例外（PATH_MODULE）判斷屬於哪個模組，
讀取要「可看」、其他要「可編輯」；WRITE_AT_VIEW 是不會改到模組資料的試算、查詢，或個別 API 自己會檢查當事人的簽核。
新增 API 檔時要在這裡登記，沒登記的只有管理員能用（tests/test_p104_permissions.py 會檢查）。
"""

from __future__ import annotations

import re

from app.models import Group, Role, User

LEVELS = {"view": 1, "edit": 2, "manage": 3}
LEVEL_LABEL = {"none": "不可看", "view": "可看", "edit": "可編輯", "manage": "可管理"}

MODULES = {
    "projects": ("專案與進度", "專案、交付清單、時程、階段閘門"),
    "documents": ("圖面與文件", "圖號申請、文件庫、BOM、翻譯、標註規範、定期複審"),
    "design": ("設計計算與知識", "機構計算、計算書、公差、DFMEA、DFM、需求、設計經驗、凸輪案例、知識搜尋"),
    "release": ("審核與發行", "自檢、審核單、設計審查、發圖單、紙本圖、廠商送審"),
    "change": ("變更管理", "ECR／ECN、影響分析、停產管理"),
    "inquiry": ("客戶詢價", "客戶需求登記、評估與回覆"),
    "sales": ("需求單與訂單", "業務需求單、藍單登錄與交期；業務只看自己的，可管理的人看全部"),
    "cost": ("成本與報價", "成本估算、工作中心費率、匯率"),
    "quality": ("品質管理", "試作問題、檢驗、管制計畫、量具、SPC、精度檢驗、分度補償、8D"),
    "production": ("生產與現場", "作業指導書、預壓、夾緊、潤滑、平板看圖、控制器參數、出貨機台與文件包"),
    "service": ("售後服務", "服務工單、現場回報、備品報價"),
    "parts": ("料件與供應商", "料號、零件族、共用件、外購件、材料、供應商"),
    "timesheet": ("設計工時", "填寫與查詢工時"),
    "reports": ("報表", "管理報表與匯出"),
    "ai": ("AI 助理", "規範與型錄問答、AI 擷取建議"),
}

COMMON = "common"  # 有職務的人都能用：個人功能、下拉選單來源，或 API 自己限管理員／當事人
ACCOUNT = "account"  # 待設定職務的人也能用

ROUTER_MODULE = {
    "auth": ACCOUNT, "help": ACCOUNT,
    **dict.fromkeys(
        ("access_review", "approval_stamp", "audit", "delegations", "erp", "feedback", "go_live", "groups", "imports", "legacy",
         "line", "maintenance",
         "notifications", "rollout", "system", "training", "users", "watermark", "workflows", "main"), COMMON),
    **dict.fromkeys(("projects", "deliverables", "schedule", "gates", "work_tasks", "work_calendar", "archive"), "projects"),
    **dict.fromkeys(("bom", "cad", "documents", "drawing_std", "i18n", "markups", "model_options", "numbering", "periodic_review", "qr",
                     "titleblock", "visual_compare"), "documents"),
    **dict.fromkeys(("calc_packs", "calcs", "cam_cases", "dfm", "fits", "fmea", "knowledge", "lessons", "mech_calc", "requirements",
                     "tolerance_stacks"), "design"),
    **dict.fromkeys(("design_reviews", "paper_copies", "portal", "reviews", "self_checks", "submittals", "transmittals"), "release"),
    **dict.fromkeys(("changes", "ecn_effectivity", "impact", "part_eol"), "change"),
    "inquiries": "inquiry",
    **dict.fromkeys(("sales_requests", "sales_orders"), "sales"),
    "costing": "cost",
    **dict.fromkeys(("control_plans", "gauges", "index_comp", "inspections", "precision", "prototypes", "quality", "spc"), "quality"),
    **dict.fromkeys(("assembly", "clamping", "lubrication", "machine_params", "machines", "preload", "ship_docs", "shop"), "production"),
    **dict.fromkeys(("field_reports", "service", "spares"), "service"),
    **dict.fromkeys(("items", "materials", "part_search", "parts", "reuse", "std_parts", "vendors"), "parts"),
    "timesheets": "timesheet",
    "reports": "reports",
    "ai": "ai",
    "ai_chat": "ai",
}

# 路徑例外（method 用 * 代表全部）；由上往下第一個符合的為準
PATH_MODULE: list[tuple[str, str, str]] = [
    ("GET", r"/api/system/notice", ACCOUNT),  # 停機公告與版號
    ("GET", r"/api/ai/status", COMMON),  # 選單判斷 AI 有沒有開
    ("GET", r"/api/dashboard/me", COMMON),  # 首頁；內容依權限過濾（filter_dashboard）
    # 各模組選專案、材料、分類時的下拉選單
    ("GET", r"/api/(projects|categories|materials|process-options|part-classes)", COMMON),
    # 首頁提醒：只回自己待簽的件數
    ("GET", r"/api/reviews/inbox/count", COMMON),
    ("GET", r"/api/reports/workload", "projects"),
    # 圖面頁顯示屬於哪項工作
    ("GET", r"/api/documents/\{doc_id\}/tasks", "projects"),
    # AI 檔案裡的比對與相似查詢，屬於文件與外購件
    ("*", r"/api/documents/\{doc_id\}/(compare|similar|versions/.*)", "documents"),
    ("*", r"/api/parts/\{part_id\}/similar", "parts"),
    ("*", r"/api/changes/ecn/\{ecn_id\}/summary", "change"),
    # 材料檔案裡的 BOM 重量統計
    ("*", r"/api/documents/\{doc_id\}/bom/rollup.*", "documents"),
]

# 「可看」就能用的非 GET
WRITE_AT_VIEW: list[str] = [
    # 查詢、試算、預覽：不寫入模組資料
    r"/api/ai/ask", r"/api/ai/chat.*", r"/api/knowledge/(ask|saved.*|click)", r"/api/bom/resolve", r"/api/impact",
    r"/api/(clamp|preload|lube)/\{\w+\}/preview", r"/api/index-comp/preview", r"/api/cam-cases/similar", r"/api/dfm/rules/test",
    r"/api/fmeas/ap", r"/api/machines/\{mid\}/params/parse", r"/api/mech-calc/\{tool\}/(compute|cam-export)",
    r"/api/documents/\{doc_id\}/options/validate", r"/api/documents/\{doc_id\}/versions/\{vid\}/geometry",
    r"/api/number-rules/\{rule_id\}/preview", r"/api/part-search/geometry.*", r"/api/std-parts/(check|parse)",
    r"/api/tolerance-stacks/calc", r"/api/shop/views",
    # P105 工作：只有可看的人也能回報自己的工作、建立自己的非專案工作；services/work_tasks 逐項檢查
    r"/api/tasks.*",
    # P106 自己的請假、加班與週報說明；核准、定稿與匯入由服務層檢查主管或管理員
    r"/api/(leave|overtime|weekly-reports|work-calendar).*",
    # 當事人才能做的簽核與回覆：API 自己會檢查是不是指定的人
    r"/api/reviews/\{review_id\}/(decide|cancel)", r"/api/projects/\{pid\}/gates/\{key\}/(decide|reopen|conditions/.*)",
    r"/api/self-checks/\{sid\}/items/\{item_id\}/review",
    r"/api/submittals/rounds/\{rid\}/(comments|decision)", r"/api/fmeas/\{fid\}/rows/\{row_id\}/action",
    r"/api/documents/\{doc_id\}/markups", r"/api/markups/.*",
]

# 頁面網址 → 模組：通知過濾用；和前端選單（lib/nav.tsx）一致，由測試檢查
PAGE_MODULE = {
    **dict.fromkeys(("/tasks", "/work-overview", "/projects", "/gates", "/weekly-reports", "/overtime", "/work-calendar",
                     "/archive"), "projects"),
    **dict.fromkeys(("/documents", "/numbers", "/drawing-standards", "/forms", "/standards", "/translations", "/periodic-review"), "documents"),
    **dict.fromkeys(("/knowledge", "/requirements", "/lessons", "/mech-calc", "/cam-cases", "/calcs", "/tolerance-stacks", "/fmeas", "/dfm"),
                    "design"),
    **dict.fromkeys(("/self-checks", "/reviews", "/design-reviews", "/transmittals", "/paper-copies", "/submittals"), "release"),
    **dict.fromkeys(("/changes", "/eol"), "change"),
    "/inquiries": "inquiry",
    **dict.fromkeys(("/sales-requests", "/orders"), "sales"),
    **dict.fromkeys(("/estimates", "/work-centers"), "cost"),
    **dict.fromkeys(("/prototypes", "/inspections", "/control-plans", "/gauges", "/spc", "/precision-tests", "/index-comp", "/quality"),
                    "quality"),
    **dict.fromkeys(("/assembly", "/preload", "/clamp", "/lube", "/shop", "/param-templates", "/machines", "/ship-packages"), "production"),
    **dict.fromkeys(("/service", "/field-reports", "/spare-quotes"), "service"),
    **dict.fromkeys(("/items", "/item-families", "/reuse", "/part-search", "/std-parts", "/parts", "/part-classes", "/materials", "/vendors"),
                    "parts"),
    "/timesheets": "timesheet",
    "/reports": "reports",
    "/ai": "ai",
}


def _t(view: str = "", edit: str = "", manage: str = "") -> dict[str, str]:
    out = dict.fromkeys(view.split(), "view")
    out.update(dict.fromkeys(edit.split(), "edit"))
    out.update(dict.fromkeys(manage.split(), "manage"))
    return out


TEMPLATES = [
    {"key": "rd_manager", "name": "研發主管", "description": "看全部模組，管理專案、設計、審核與變更",
     "permissions": _t("quality production service", "inquiry cost parts ai", "projects documents design release change timesheet reports sales")},
    {"key": "engineer", "name": "機構工程師", "description": "設計、出圖、送審與變更",
     "permissions": _t("quality production service", "inquiry projects documents design release change parts timesheet ai sales")},
    {"key": "sales", "name": "業務", "description": "開需求單、看自己的訂單、客戶詢價與售後，圖面只能看",
     "permissions": _t("projects documents production parts", "inquiry service sales")},
    {"key": "sales_manager", "name": "業務主管", "description": "看全部業務的需求單與訂單，其他和業務相同",
     "permissions": _t("projects documents production parts reports", "inquiry service", "sales")},
    {"key": "purchasing", "name": "採購", "description": "料件、供應商與發圖",
     "permissions": _t("projects documents change", "parts release cost")},
    {"key": "quality", "name": "品保", "description": "檢驗、量具與品質異常",
     "permissions": _t("projects documents design change parts", "quality release production service")},
    {"key": "shop", "name": "現場", "description": "看圖、組裝紀錄與檢驗",
     "permissions": _t("documents parts", "production quality")},
]


def clean(perms: dict | None) -> dict[str, str]:
    """整理要存的權限：不認得的模組或等級直接擋下，「不可看」不存。"""
    out = {}
    for k, v in (perms or {}).items():
        if k not in MODULES:
            raise ValueError(f"沒有這個模組：{k}")
        if v in (None, "", "none"):
            continue
        if v not in LEVELS:
            raise ValueError(f"沒有這個等級：{v}")
        out[k] = v
    return {k: out[k] for k in MODULES if k in out}


UNASSIGNED: dict[str, str] = {}  # 沒有職務的人的權限（測試舊功能時由 conftest 換成 FULL）
FULL = dict.fromkeys(MODULES, "manage")


def job_groups(user: User) -> list[Group]:
    return [g for g in user.groups if g.permissions]


def of(user: User) -> dict[str, str]:
    if user.role == Role.admin:
        return dict(FULL)
    groups = job_groups(user)
    if not groups:
        return dict(UNASSIGNED)
    out: dict[str, str] = {}
    for g in groups:
        for k, v in g.permissions.items():
            if k in MODULES and LEVELS.get(v, 0) > LEVELS.get(out.get(k, ""), 0):
                out[k] = v
    return out


def needs_job(user: User) -> bool:
    return user.role != Role.admin and not job_groups(user) and not UNASSIGNED


def can(user: User, module: str, level: str = "view") -> bool:
    if module in (COMMON, ACCOUNT):
        return module == ACCOUNT or not needs_job(user)
    return LEVELS.get(of(user).get(module, ""), 0) >= LEVELS[level]


# ---------------------------------------------------------------- API 檢查


def route_module(endpoint_module: str, method: str, path: str) -> str | None:
    for m, pat, mod in PATH_MODULE:
        if m in ("*", method) and re.fullmatch(pat, path):
            return mod
    return ROUTER_MODULE.get(endpoint_module.rsplit(".", 1)[-1])


def required_level(method: str, path: str) -> str:
    if method in ("GET", "HEAD") or any(re.fullmatch(p, path) for p in WRITE_AT_VIEW):
        return "view"
    return "edit"


_routes: dict[tuple[str, str, str], tuple[str | None, str]] = {}


def deny_reason(user: User, endpoint_module: str, method: str, path: str) -> str | None:
    """不能用這個 API 時回傳原因，可以用回傳 None。"""
    if user.role == Role.admin:
        return None
    key = (endpoint_module, method, path)
    if key not in _routes:
        _routes[key] = (route_module(*key), required_level(method, path))
    module, level = _routes[key]
    if module == ACCOUNT:
        return None
    if needs_job(user):
        return "你的帳號還沒有設定職務，請聯絡管理員"
    if module is None:
        return "權限不足"
    if module == COMMON or can(user, module, level):
        return None
    return f"你的職務沒有「{MODULES[module][0]}」的{'編輯' if level == 'edit' else '查看'}權限"


def view_only(user: User, endpoint_module: str, method: str, path: str) -> bool:
    """這個 API 所屬的模組只給「可看」的工程師：這次請求當成檢視者，各服務算出來的「能不能編輯」才會一致。"""
    if user.role != Role.engineer:
        return False
    module = route_module(endpoint_module, method, path)
    return module in MODULES and not can(user, module, "edit")


# ---------------------------------------------------------------- 跨模組資料過濾


def session_can(db, module: str) -> bool:
    """這次請求的使用者能不能看某個模組（deps 會把使用者放在 session）；背景工作沒有使用者，不限制。"""
    user = db.info.get("pdm_user")
    return user is None or can(user, module)


def page_module(link: str) -> str | None:
    path = (link or "").split("?")[0].split("#")[0]
    return PAGE_MODULE.get("/" + path.strip("/").split("/")[0]) if path.startswith("/") else None


def hidden_pages(user: User) -> list[str]:
    return [p for p, m in PAGE_MODULE.items() if not can(user, m)]


# 首頁待辦的項目 → 模組；沒列到的是個人項目，都會顯示
DASHBOARD = {
    "pending": "release", "returned": "release", "submittals": "release", "submittals_overdue": "release", "transmittals": "release",
    "transmittals_overdue": "release", "paper_recall": "release", "paper_loans": "release", "dr_actions": "release",
    "dr_actions_overdue": "release",
    "checkouts": "documents", "released": "documents", "numbers_expiring": "documents", "periodic_review": "documents",
    "ecrs": "change", "ecns": "change",
    "tasks": "projects", "tasks_overdue": "projects", "overtime_to_approve": "projects", "weekly_to_finalize": "projects",
    "deliverables": "projects", "deliverables_overdue": "projects", "gates_to_sign": "projects", "gate_conditions": "projects",
    "gate_conditions_overdue": "projects",
    "field_reports": "service", "service_assigned": "service", "warranty_expiring": "service",
    "assembly_open": "production", "ship_packages_pending": "production", "machine_params_deviation": "production",
    "quality_mine": "quality", "quality_actions": "quality", "quality_to_approve": "quality", "quality_vendor_replied": "quality",
    "gauges_due": "quality", "gauges_borrowed": "quality", "fixtures_review": "quality", "spc_alarms": "quality",
    "control_plans_review": "quality",
    "inquiry_eval": "inquiry", "inquiry_overdue": "inquiry",
    **dict.fromkeys(("requests_to_dispatch", "requests_to_confirm", "requests_need_info", "orders_to_check", "orders_wrong",
                     "orders_at_risk"), "sales"),
}


def filter_dashboard(user: User, data: dict) -> dict:
    for k, m in DASHBOARD.items():
        if can(user, m):
            continue
        if k in data["counts"]:
            data["counts"][k] = 0
        if isinstance(data.get(k), list):
            data[k] = []
    return data
