# ruff: noqa: E501  （試用資料是內容，一列一筆比較好對照）
"""試用資料（P111）：測試機用。由 deploy/install.sh --trial 與 deploy/trial.sh 呼叫。

    python -m app.tools.trial seed              建立試用帳號與資料
    python -m app.tools.trial reset             清空全部資料後重新建立（管理員密碼不變）
    python -m app.tools.trial reset --empty     清空成沒有試用資料的系統（舊系統試匯用）
    python -m app.tools.trial accounts          顯示試用帳號

- 只有 .env 設定 PDM_TRIAL=true 的主機可以執行，正式機一律拒絕。
- 帳號密碼共用一組，由 .env 的 PDM_TRIAL_PASSWORD 指定，資料庫只存雜湊。
- 資料用各職務自己的帳號、走系統的 API 建立，權限、通知與編號都和實際操作相同。
- 客戶、人名與機型都是虛構的；日期以執行當天推算。
"""

from __future__ import annotations

import argparse
import io
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select, text

from app.config import get_settings

KEY = "trial"

# 帳號、姓名、部門、職務範本、角色
PEOPLE: list[tuple[str, str, str, str, str]] = [
    ("rd-lead", "林志豪", "設計部", "rd_manager", "engineer"),
    ("eng1", "陳建宏", "設計部", "engineer", "engineer"),
    ("eng2", "吳佩珊", "設計部", "engineer", "engineer"),
    ("sales1", "黃雅婷", "業務部", "sales", "viewer"),
    ("sales2", "蔡明哲", "業務部", "sales", "viewer"),
    ("sales-lead", "許文彬", "業務部", "sales_manager", "viewer"),
    ("qa1", "郭品妤", "品保", "quality", "engineer"),
    ("shop1", "賴俊傑", "現場", "shop", "engineer"),
]
CUSTOMERS = {"示範精機": "sales1", "範例航太": "sales1", "試用模具": "sales2", "樣品自動化": "sales2"}

# 試用帳號要試的項目（services/go_live.py 的 code → 帳號）。AI 與 LINE 要先設定才能試，設定後由管理員指派
ASSIGN = {
    "work.overview": "rd-lead", "work.dispatch": "rd-lead", "sales.dispatch": "rd-lead", "work.weekly": "rd-lead", "sales.order_progress": "rd-lead",
    "work.report": "eng1", "sales.order_entry": "eng1", "flow.upload": "eng2", "flow.review": "eng2",
    "sales.request": "sales1", "sales.confirm": "sales1", "sales.order_check": "sales2", "sales.team": "sales-lead",
    "quality.issue": "qa1", "shop.machine": "shop1", "account.jobs": "admin", "import.legacy": "admin",
}


class TrialError(Exception):
    pass


def require_trial() -> None:
    if not get_settings().trial:
        raise TrialError("這台主機沒有設定 PDM_TRIAL=true，不是試用機，拒絕執行。正式機的資料不會被變更。")


# ---------------------------------------------------------------- 以某個帳號的身分呼叫系統


class Api:
    """在程式內直接呼叫 PDM 的 API，權限檢查和瀏覽器操作完全相同。"""

    def __init__(self) -> None:
        from fastapi.testclient import TestClient

        from app.main import app
        from app.models import User
        from app.db import SessionLocal
        from app.security import create_access_token

        self.client = TestClient(app)
        self.session, self.token, self.user = SessionLocal, create_access_token, User
        self.ids: dict[str, int] = {}

    def load_users(self) -> None:
        with self.session() as db:
            self.ids = {u.username: u.id for u in db.scalars(select(self.user))}

    def __call__(self, who: str, method: str, path: str, body=None, **kw):
        h = {"Authorization": f"Bearer {self.token(self.ids[who])}"}
        r = self.client.request(method, path, headers=h, **({"json": body} if body is not None else {}), **kw)
        if r.status_code >= 300:
            raise TrialError(f"建立試用資料失敗：{who} {method} {path} → {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None


# ---------------------------------------------------------------- 日期


class Days:
    """以今天推算的工作天。"""

    def __init__(self, today: date) -> None:
        self.today = today

    def __call__(self, n: int) -> str:
        """今天起第 n 個工作天（負數往前）；0 是今天，今天放假時順延。"""
        d, step = self.today, 1 if n >= 0 else -1
        while d.weekday() >= 5:
            d += timedelta(days=step)
        for _ in range(abs(n)):
            d += timedelta(days=step)
            while d.weekday() >= 5:
                d += timedelta(days=step)
        return d.isoformat()

    def cal(self, n: int) -> str:
        return (self.today + timedelta(days=n)).isoformat()

    def saturday(self) -> str:
        return (self.today + timedelta(days=(5 - self.today.weekday()) % 7 or 7)).isoformat()


# ---------------------------------------------------------------- 圖面


def drawing(number: str, title: str, kind: str, dims: tuple[int, int, int], note: str = "") -> bytes:
    """一頁 A3 示意圖：外框、標題欄與簡單的外形，只用來試操作。"""
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    from app.services.watermark import _font_name, font_path

    font, (w, h), buf = _font_name(font_path()), landscape(A3), io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w, h))
    c.setTitle(f"{number} {title}")
    c.setLineWidth(1)
    c.rect(10 * mm, 10 * mm, w - 20 * mm, h - 20 * mm)
    d, length, bore = dims
    s = min(115 * mm / d, 130 * mm / length)  # 圖面比例
    cx, cy, sx = 110 * mm, 165 * mm, 225 * mm
    r, half = d * s / 2, length * s / 2
    # 正面
    c.setLineWidth(0.9)
    if kind == "housing":
        c.roundRect(cx - r, cy - r, 2 * r, 2 * r, 5 * mm)
    else:
        c.circle(cx, cy, r)
    c.circle(cx, cy, bore * s / 2)
    c.setLineWidth(0.5)
    n, pcd = (12, 0.8) if kind == "cam" else (8, 0.82)
    from math import cos, pi, sin

    for i in range(n):
        a = 2 * pi * i / n + pi / n
        c.circle(cx + r * pcd * cos(a), cy + r * pcd * sin(a), (3.5 if kind == "cam" else 1.8) * mm)
    # 側面
    c.setLineWidth(0.9)
    c.rect(sx, cy - r, 2 * half, 2 * r)
    if kind == "cam":  # 凸輪的滾子槽示意
        c.setLineWidth(0.5)
        for i in range(1, 5):
            x = sx + 2 * half * i / 5
            c.bezier(x, cy - r, x + 7 * mm, cy - r / 3, x - 7 * mm, cy + r / 3, x, cy + r)
    elif kind == "assembly":
        c.setLineWidth(0.5)
        c.rect(sx + half * 0.3, cy - r * 0.6, half * 1.4, r * 1.2)
        c.rect(sx - 8 * mm, cy - r * 0.35, 8 * mm, r * 0.7)
    # 中心線與尺寸
    c.setLineWidth(0.3)
    c.setDash(8, 3)
    c.line(cx - r - 8 * mm, cy, cx + r + 8 * mm, cy)
    c.line(cx, cy - r - 8 * mm, cx, cy + r + 8 * mm)
    c.line(sx - 12 * mm, cy, sx + 2 * half + 8 * mm, cy)
    c.setDash()
    c.setFont(font, 11)
    y = cy - r - 16 * mm
    c.line(cx - r, y, cx + r, y)
    c.drawCentredString(cx, y + 2 * mm, f"{'□' if kind == 'housing' else 'Ø'}{d}")
    c.line(sx, y, sx + 2 * half, y)
    c.drawCentredString(sx + half, y + 2 * mm, f"{length} ±0.1")
    c.drawString(sx + 2 * half + 12 * mm, cy + 3 * mm, f"Ø{bore} H7")
    # 技術要求與標題欄
    c.setFont(font, 10)
    lines = ["技術要求：", "1. 未註公差依 ISO 2768-mK。", "2. 未註倒角 C1，去毛邊。", *([f"3. {note}"] if note else [])]
    for i, t in enumerate(lines):
        c.drawString(18 * mm, 58 * mm - i * 6 * mm, t)
    tx, ty, tw = w - 190 * mm, 10 * mm, 180 * mm
    c.setLineWidth(0.8)
    c.rect(tx, ty, tw, 40 * mm)
    for i in range(1, 4):
        c.line(tx, ty + i * 10 * mm, tx + tw, ty + i * 10 * mm)
    c.line(tx + 28 * mm, ty, tx + 28 * mm, ty + 40 * mm)
    for i, (k, v) in enumerate([("備註", "試用資料，不是正式圖面"), ("單位／比例", "mm　1:2　第一角法"), ("名稱", title), ("圖號", number)]):
        c.drawString(tx + 3 * mm, ty + (i * 10 + 3.5) * mm, k)
        c.drawString(tx + 31 * mm, ty + (i * 10 + 3.5) * mm, v)
    c.save()
    return buf.getvalue()


# ---------------------------------------------------------------- 建立資料


def has_data() -> bool:
    from app.db import SessionLocal
    from app.models import Document, Project, SalesOrder, SalesRequest, User

    with SessionLocal() as db:
        return bool(db.scalar(select(func.count(User.id))) > 1 or any(
            db.scalar(select(func.count(m.id))) for m in (Document, Project, SalesOrder, SalesRequest)))


def marker() -> dict | None:
    from app.db import SessionLocal
    from app.models import SystemSetting

    with SessionLocal() as db:
        s = db.get(SystemSetting, KEY)
        return dict(s.value) if s else None


def seed(password: str, today: date | None = None, say=print) -> dict:
    """建立全部試用資料；回傳帳號清單。"""
    require_trial()
    if len(password) < 8:
        raise TrialError("試用帳號的密碼至少 8 個字，請設定 PDM_TRIAL_PASSWORD")
    if marker():
        raise TrialError("已經有試用資料。要重新開始請執行 ./trial.sh reset")
    if has_data():
        raise TrialError("系統裡已經有資料，不會混入試用資料。要清空後重新建立請執行 ./trial.sh reset")
    from app.db import SessionLocal
    from app.models import SystemSetting
    from app.services import reports
    from app.version import VERSION

    api, day = Api(), Days(today or reports.today())
    say("建立帳號與職務")
    _people(api, password)
    say("建立專案、圖面與工作")
    docs = _documents(api, day, _projects(api))
    tasks = _tasks(api, day, docs)
    say("建立需求單、詢價與訂單")
    inquiry = _requests(api, day)
    machines = _orders(api, day, docs, inquiry)
    say("建立設計變更、工時、週報、加班、服務與品質資料")
    _others(api, day, docs, tasks, machines)
    say("載入說明文章與試用項目")
    _help(api)
    _go_live(api)
    with SessionLocal() as db:
        db.add(SystemSetting(key=KEY, value={"version": VERSION, "seeded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                             "accounts": [p[0] for p in PEOPLE]}))
        db.commit()
    return {"accounts": accounts()}


def _people(api: Api, password: str) -> None:
    from app.db import SessionLocal
    from app.models import User
    from app.services import permissions

    api.load_users()
    admin = get_settings().admin_username
    if admin not in api.ids:
        raise TrialError(f"找不到管理員帳號 {admin}，請先啟動系統一次")
    api.ids["admin"] = api.ids[admin]
    for username, name, dept, _, role in PEOPLE:
        u = api("admin", "POST", "/api/users", {"username": username, "display_name": name, "password": password, "department": dept, "role": role})
        api.ids[username] = u["id"]
    with SessionLocal() as db:  # 共用密碼，不要求第一次登入改密碼
        for u in db.scalars(select(User).where(User.id.in_([api.ids[p[0]] for p in PEOPLE]))):
            u.must_change_password = False
        db.commit()
    for t in permissions.TEMPLATES:
        api("admin", "POST", "/api/groups", {"name": t["name"], "description": t["description"], "permissions": t["permissions"],
                                             "member_ids": [api.ids[p[0]] for p in PEOPLE if p[3] == t["key"]]})
    for g in api("admin", "GET", "/api/groups"):  # 預設審核流程用的群組：研發主管審核
        if g["name"] == "審核人員":
            api("admin", "PUT", f"/api/groups/{g['id']}", {
                "name": g["name"], "description": g["description"],
                "member_ids": list({*(m["id"] for m in g["members"]), api.ids["rd-lead"]})})


def _projects(api: Api) -> dict[str, int]:
    rows = [
        ("T4-250", "四軸滾子凸輪轉台 T4-250", "盤面 Ø250，立臥兩用；配合示範精機的加工中心。", "eng1"),
        ("T5-320", "五軸轉台 T5-320", "C 軸盤面 Ø320、傾斜軸 ±110°，雙軸滾子凸輪傳動。", "rd-lead"),
        ("SW-200", "搖擺頭 SW-200", "門型加工機用，A 軸 ±110°，滾子凸輪傳動。", "eng2"),
    ]
    return {code: api("rd-lead", "POST", "/api/projects", {"code": code, "name": name, "description": desc, "owner_id": api.ids[owner]})["id"]
            for code, name, desc, owner in rows}


def _documents(api: Api, day: Days, projects: dict[str, int]) -> dict[str, dict]:
    """圖號 → 文件。數字是第幾個工作天發行的，review 送審中、work 設計中、out 簽出中。T4-200 與 SW-150 是已經在賣的機種，沒有開發專案。"""
    rows = [
        ("T4200AA0000", "T4-200 總組立", "assembly", (300, 190, 100), "", "", "eng1", -90),
        ("T4200AB0100", "T4-200 轉台本體", "housing", (280, 160, 180), "軸承座孔同軸度 0.005，依 ISO 1101。", "", "eng1", -90),
        ("SW150AA0000", "SW-150 總組立", "assembly", (260, 240, 80), "", "", "eng2", -120),
        ("T4250AA0000", "T4-250 總組立", "assembly", (360, 210, 120), "", "T4-250", "eng1", "work"),
        ("T4250AB0100", "T4-250 轉台本體", "housing", (330, 180, 210), "軸承座孔同軸度 0.005，依 ISO 1101。", "T4-250", "eng1", -2),
        ("T4250AC0100", "T4-250 滾子凸輪", "cam", (96, 210, 42), "齒面滲碳淬火 HRC 58～62，壓力角依計算書。", "T4-250", "eng1", "review"),
        ("T4250AD0100", "T4-250 出力軸", "shaft", (248, 96, 120), "盤面平面度 0.005，端面偏擺 0.005。", "T4-250", "eng2", "work"),
        ("T5320AA0000", "T5-320 總組立", "assembly", (460, 320, 150), "", "T5-320", "eng1", "work"),
        ("T5320AB0100", "T5-320 傾斜軸本體", "housing", (420, 260, 260), "", "T5-320", "eng2", "out"),
        ("SW200AA0000", "SW-200 總組立", "assembly", (300, 280, 90), "", "SW-200", "eng2", -10),
        ("SW200AC0100", "SW-200 滾子凸輪", "cam", (88, 190, 38), "齒面滲碳淬火 HRC 58～62。", "SW-200", "eng2", -11),
        ("SW200AD0100", "SW-200 軸端蓋", "shaft", (220, 36, 90), "油封座孔依 JIS B 2402-1。", "SW-200", "eng2", -11),
    ]
    out: dict[str, dict] = {}
    for number, title, kind, dims, note, project, who, state in rows:
        pdf = drawing(number, title, kind, dims, note)
        d = api(who, "POST", "/api/documents", files={"file": (f"{number}.pdf", pdf, "application/pdf")},
                data={"title": title, "doc_type": "drawing_2d", "doc_number": number, "comment": "初版",
                      **({"project_id": str(projects[project])} if project else {})})
        out[number] = {"id": d["id"], "project": projects.get(project), "who": who}
        if state == "review" or isinstance(state, int):
            r = api(who, "POST", "/api/reviews", {"document_ids": [d["id"]], "title": f"{number} {title} 發行", "comment": "請審核"})
            if isinstance(state, int):
                api("rd-lead", "POST", f"/api/reviews/{r['id']}/decide", {"decision": "approve", "comment": "核准"})
                _backdate(d["id"], day(state))
        elif state == "out":
            api(who, "POST", f"/api/documents/{d['id']}/checkout")
    return out


def _backdate(doc_id: int, on: str) -> None:
    """已發行的圖面改成過去的日期，才能登錄更早出貨的機台，工作的完成日也合理。"""
    from app.db import SessionLocal
    from app.models import Document

    at = datetime.combine(date.fromisoformat(on), datetime.min.time(), timezone.utc) + timedelta(hours=2)  # 台北上午 10 點
    with SessionLocal() as db:
        d = db.get(Document, doc_id)
        d.created_at = at - timedelta(days=2)
        for v in d.versions:
            v.created_at, v.released_at = at - timedelta(days=2), at
        db.commit()


def _tasks(api: Api, day: Days, docs: dict[str, dict]) -> dict[str, int]:
    """各專案的工作：完成、進行中、逾期、卡住、等前置工作都有。"""
    t4, t5, sw = (docs[n]["project"] for n in ("T4250AA0000", "T5320AA0000", "SW200AA0000"))
    # 鍵, 專案, 階段, 名稱, 負責人, 開始, 完成, 工時, 前置, 圖面, 動作
    rows = [
        ("a1", t4, "需求確認", "規格與安裝介面確認", "eng1", -24, -20, 12, [], [], ["start", "done"]),
        ("a2", t4, "方案設計", "凸輪曲線、壓力角與接觸應力計算", "eng1", -19, -13, 24, ["a1"], [], ["start", "done"]),
        ("a3", t4, "方案設計", "馬達、減速比與主軸承選型", "eng2", -19, -12, 20, ["a1"], [], ["start", "done"]),
        ("a4", t4, "圖面發行", "轉台本體出圖", "eng1", -11, -2, 24, ["a2"], ["T4250AB0100"], ["start"]),
        ("a5", t4, "圖面發行", "滾子凸輪、出力軸與總組立出圖", "eng1", -6, 3, 32, ["a2"], ["T4250AC0100", "T4250AD0100", "T4250AA0000"], ["start"]),
        ("a6", t4, "圖面發行", "油封與油環溝配合確認", "eng2", -5, -2, 8, ["a3"], [], ["start"]),
        ("a7", t4, "設計驗證", "試作組裝與預壓確認", "eng1", 6, 14, 30, ["a4", "a5"], [], []),
        ("b1", t5, "需求確認", "客戶規格與干涉範圍確認", "rd-lead", -12, -8, 12, [], [], ["start", "done"]),
        ("b2", t5, "方案設計", "雙軸配置與方案比較", "eng1", -7, 2, 30, ["b1"], ["T5320AA0000"], ["start"]),
        ("b3", t5, "方案設計", "傾斜軸不平衡扭矩與剎車能力檢討", "eng2", -6, 1, 20, ["b1"], [], ["start", "block"]),
        ("b4", t5, "細部設計", "傾斜軸本體 3D 設計", "eng2", 2, 12, 40, ["b2", "b3"], ["T5320AB0100"], []),
        ("b5", t5, "細部設計", "旋轉接頭與油路配置", "eng1", 4, 13, 24, ["b2"], [], []),
        ("c1", sw, "圖面發行", "搖擺頭全部加工圖發行", "eng2", -30, -9, 60, [], ["SW200AA0000", "SW200AC0100", "SW200AD0100"], ["start"]),
        ("c2", sw, "設計驗證", "組裝與背隙量測", "eng2", -8, -3, 24, ["c1"], [], ["start", "done"]),
        ("c3", sw, "設計驗證", "定位精度驗證（ISO 230-2）", "eng2", -2, 2, 16, ["c2"], [], ["start"]),
        ("c4", sw, "結案", "驗證報告與結案", "eng2", 3, 8, 8, ["c3"], [], []),
    ]
    ids: dict[str, int] = {}
    for key, project, stage, title, who, start, due, hours, deps, papers, actions in rows:
        t = api("rd-lead", "POST", "/api/tasks", {
            "title": title, "project_id": project, "owner_id": api.ids[who], "stage": stage, "start_date": day(start), "due_date": day(due),
            "hours": hours, "depends_on_ids": [ids[k] for k in deps], "document_ids": [docs[n]["id"] for n in papers]})
        ids[key] = t["id"]
        for a in actions:
            now = api(who, "GET", f"/api/tasks/{t['id']}")["status"]
            if a == "start" and now != "not_started":
                continue  # 圖面已經發行，系統自動更新狀態
            api(who, "POST", f"/api/tasks/{t['id']}/report", {"action": a, "text": "等客戶提供夾具與工件重量" if a == "block" else ""})
            if a == "done":
                _finished_on(t["id"], day(due))
    return ids


def _finished_on(task_id: int, on: str) -> None:
    """完成日改成排定的那天：試用資料都在今天建立，不改的話每項完成的工作都會顯示逾期。"""
    from app.db import SessionLocal
    from app.models import WorkTask

    with SessionLocal() as db:
        db.get(WorkTask, task_id).completed_at = datetime.combine(
            date.fromisoformat(on), datetime.min.time(), timezone.utc) + timedelta(hours=8)  # 台北下午 4 點
        db.commit()


def _request(api: Api, who: str, customer: str, kind: str, note: str, wanted: str, **kw) -> int:
    return api(who, "POST", "/api/sales-requests", {"kind": kind, "note": note, "customer": customer, "wanted_on": wanted, **kw})["id"]


def _finish(api: Api, rid: int, who: str, name: str) -> None:
    """負責人附上檔案並回報完成 → 業務待確認。"""
    tid = api(who, "GET", f"/api/sales-requests/{rid}")["task"]["id"]
    pdf = drawing("外形圖", name, "assembly", (360, 210, 120))
    api(who, "POST", f"/api/tasks/{tid}/files", files={"file": (f"{name}.pdf", pdf, "application/pdf")})
    api(who, "POST", f"/api/tasks/{tid}/report", {"action": "done"})


def _requests(api: Api, day: Days) -> int:
    """每種狀態的需求單，以及兩張詢價。回傳已送評估的詢價 id。"""
    for customer, who in CUSTOMERS.items():
        api("rd-lead", "PUT", "/api/sales-orders/customers", {"items": [{"customer": customer, "user_id": api.ids[who]}]})

    def go(rid: int, who: str, promised: int, reason: str = "") -> None:
        api("rd-lead", "POST", f"/api/sales-requests/{rid}/dispatch", {
            "owner_id": api.ids[who], "promised_on": day(promised), "hours": 6, "reason": reason})

    # 已結案
    r = _request(api, "sales1", "範例航太", "技術資料", "請提供 SW-150 的外形尺寸與重量，客戶要確認主軸頭負載。", day(3))
    go(r, "eng2", 2)
    _finish(api, r, "eng2", "SW-150 外形與重量")
    api("sales1", "POST", f"/api/sales-requests/{r}/confirm")
    # 業務退回，設計部重做中
    r = _request(api, "sales2", "試用模具", "外形圖", "請提供 T4-200 立式安裝的外形圖，要標安裝孔位。", day(4))
    go(r, "eng1", 3)
    _finish(api, r, "eng1", "T4-200 立式外形圖")
    api("sales2", "POST", f"/api/sales-requests/{r}/reject", {"text": "少標馬達側的總高，客戶要確認護罩空間"})
    # 待業務確認
    r = _request(api, "sales1", "示範精機", "報價用圖", "報價要附 T4-200 的外形圖與盤面 T 溝尺寸。", day(5))
    go(r, "eng2", 4)
    _finish(api, r, "eng2", "T4-200 報價用外形圖")
    # 進行中，比業務希望的晚
    r = _request(api, "sales2", "樣品自動化", "配置修改", "T4-200 馬達改為直角配置，請確認干涉與總長。", day(4))
    go(r, "eng1", 8, "目前手上有兩張圖要先發行")
    # 待補充
    r = _request(api, "sales2", "試用模具", "規格確認", "客戶問能不能連續分度，請確認發熱。", day(6))
    api("rd-lead", "POST", f"/api/sales-requests/{r}/ask", {"text": "請補充每分鐘分度次數、工件重量與每天運轉時數"})
    # 待派工
    _request(api, "sales1", "示範精機", "外形圖", "請提供 T5-320 的外形圖與迴轉範圍，客戶要做機台配置。", day(7))
    _request(api, "sales2", "樣品自動化", "技術資料", "請提供 T4-200 的夾緊扭矩與容許切削力資料。", day(9))

    q = api("sales1", "POST", "/api/inquiries", {
        "title": "五軸轉台 T5-320 兩台", "customer": "範例航太", "contact": "王小姐", "product_type": "rotary5", "quantity": 2, "reply_due": day(4),
        "application": "鋁合金結構件五面加工", "assignee_id": api.ids["eng1"],
        "items": [{"key": "", "label": "盤面直徑", "criterion": ">=", "value": 320, "unit": "mm", "priority": "must"},
                  {"key": "", "label": "傾斜範圍", "criterion": "text", "note": "±110°", "priority": "must"},
                  {"key": "", "label": "分度精度", "criterion": "<=", "value": 10, "unit": "arcsec", "priority": "should"}]})
    api("sales1", "POST", f"/api/inquiries/{q['id']}/submit")
    api("sales2", "POST", "/api/inquiries", {"title": "四軸轉台 T4-200 交期詢問", "customer": "樣品自動化", "product_type": "rotary4",
                                             "quantity": 1, "reply_due": day(6), "notes": "客戶希望三個月內交機"})
    return q["id"]


def _orders(api: Api, day: Days, docs: dict[str, dict], inquiry: int) -> dict[str, int]:
    """每種狀態的訂單；機台由現場登錄，訂單編號相同就自動連到訂單。回傳序號 → 機台 id。"""
    def order(number: str, customer: str, ordered: int, due: int, lines: list[tuple], ok: bool = True, **kw) -> int:
        o = api("eng1", "POST", "/api/sales-orders", {
            "number": number, "customer": customer, "sales_id": api.ids[CUSTOMERS[customer]], "ordered_on": day(ordered), "due_on": day(due),
            "lines": [{"model": m, "quantity": n, "spec": spec, "part_no": part, "accessory": acc} for m, n, spec, part, acc in lines], **kw})
        if ok:
            api(CUSTOMERS[customer], "POST", f"/api/sales-orders/{o['id']}/check", {"ok": True})
        return o["id"]

    machines: dict[str, int] = {}

    def machine(serial: str, model: str, order_no: str, customer: str, status: str = "building", built: int = -8, shipped: int | None = None) -> None:
        m = api("shop1", "POST", "/api/machines", {
            "serial": serial, "model_document_id": docs[model]["id"], "customer": customer, "order_no": order_no, "status": status,
            "built_on": day(built), **({"shipped_on": day(shipped)} if shipped is not None else {})})
        machines[serial] = m["id"]

    t4, sw = "T4200AA0000", "SW150AA0000"
    # 已出貨（全部出完，自動結案）
    order("TEST-1001", "範例航太", -70, -12, [("SW-150 搖擺頭", 1, "A 軸 ±110°，附編碼器", sw, False)], stage="assembly")
    machine("SW150-0001", sw, "TEST-1001", "範例航太", "shipped", -25, -14)
    # 分批出貨（3 台出 1 台）
    order("TEST-1002", "示範精機", -50, 8, [("T4-200 四軸轉台", 3, "立式，馬達後置", t4, False)], stage="assembly")
    machine("T4200-0001", t4, "TEST-1002", "示範精機", "shipped", -20, -3)
    machine("T4200-0002", t4, "TEST-1002", "示範精機")
    machine("T4200-0003", t4, "TEST-1002", "示範精機")
    # 已逾期
    order("TEST-1003", "試用模具", -55, -4, [("T4-200 四軸轉台", 1, "臥式，馬達側置", t4, False)], stage="assembly",
          special="出貨前要附 ISO 230-2 精度檢驗報告")
    machine("T4200-0004", t4, "TEST-1003", "試用模具", "building", -5)
    # 可能延誤（採購超過預定日）
    o = order("TEST-1004", "樣品自動化", -40, 12, [("T4-200 四軸轉台", 2, "馬達直角配置", t4, False), ("尾座 TS-250", 2, "", "", True)],
              special="馬達改為直角配置，出貨前要確認干涉")
    api("rd-lead", "PUT", f"/api/sales-orders/{o}/stages/purchase", {"status": "in_progress", "note": "直角減速機還沒到"})
    # 正常，新設計：連到專案與詢價
    order("TEST-1005", "範例航太", -3, 85, [("T5-320 五軸轉台", 2, "C 軸 Ø320，傾斜 ±110°", "", False)], design_need="new",
          project_id=docs["T5320AA0000"]["project"], inquiry_id=None)
    # 業務回報要修改
    o = order("TEST-1006", "試用模具", -2, 60, [("T4-200 四軸轉台", 1, "立式", t4, False)], ok=False)
    api("sales2", "POST", f"/api/sales-orders/{o}/check", {"ok": False, "text": "客戶改成 2 台，請更新數量"})
    # 待業務核對
    order("TEST-1007", "示範精機", -1, 55, [("T4-200 四軸轉台", 1, "立式，加大夾緊扭矩", t4, False)], ok=False, special="附第三方校正報告")
    order("TEST-1008", "樣品自動化", 0, 70, [("SW-150 搖擺頭", 1, "", sw, False)], ok=False)
    from app.db import SessionLocal
    from app.services import sales_orders

    with SessionLocal() as db:  # 平常每 10 分鐘比對一次，這裡先比對，登入就看得到正確的出貨與延誤
        sales_orders.sync(db)
        db.commit()
    return machines


def _others(api: Api, day: Days, docs: dict[str, dict], tasks: dict[str, int], machines: dict[str, int]) -> None:
    # 設計變更：已送審，等主管核准
    ecr = api("eng1", "POST", "/api/changes/ecr", {
        "title": "轉台本體增加排屑斜面", "reason": "現場回報切屑容易堆積在本體側邊", "before_text": "側邊為平面", "after_text": "側邊改為 15° 斜面",
        "description": "不影響安裝尺寸，木模要修改。", "document_ids": [docs["T4200AB0100"]["id"]]})
    api("eng1", "POST", f"/api/changes/ecr/{ecr['id']}/submit", {})
    # 工時：最近幾天
    for who, key, activity_hours in (("eng1", "a5", (6, 7, 4)), ("eng1", "b2", (2, 1, 3)), ("eng2", "a6", (4, 3, 2)), ("eng2", "c3", (4, 5, 5))):
        for i, h in enumerate(activity_hours, 1):
            d = day(-i)
            if date.fromisoformat(d) <= day.today:
                api(who, "POST", "/api/timesheets", {"work_date": d, "task_id": tasks[key], "hours": h})
    # 加班：等主管核准
    api("eng2", "POST", "/api/overtime", {"date": day.saturday(), "start": "08:00", "end": "12:00", "task_id": tasks["c3"], "content": "定位精度量測，趕結案"})
    # 週報：等主管定稿
    api("rd-lead", "POST", "/api/weekly-reports/generate")
    # 售後：品保開服務工單並負責處理
    api("qa1", "POST", "/api/service/orders", {"serial": "SW150-0001", "type": "repair", "problem": "客戶反映 A 軸轉到 90° 附近有異音",
                                               "scheduled_on": day(3), "assignee_id": api.ids["qa1"]})
    # 品質異常：品保負責，現場有一項行動
    x = api("qa1", "POST", "/api/quality/issues", {"title": "出力軸端面偏擺超差", "description": "T4200-0002 組裝後端面偏擺 0.012，規格 0.005。",
                                                   "severity": "major", "category": "accuracy", "owner_id": api.ids["qa1"], "quantity": 1})
    api("qa1", "POST", f"/api/quality/issues/{x['id']}/actions", {"stage": "containment", "text": "量測軸承座孔與盤面的同軸度，確認偏擺來源",
                                                                  "owner_id": api.ids["shop1"], "due_on": day(3)})


def _help(api: Api) -> None:
    """說明中心：內建文章與試用指南（指南只放在試用機，不是內建文章）。"""
    from app.tools import trial_guide as g

    api("admin", "POST", "/api/help/defaults")
    api("admin", "POST", "/api/help", {"slug": g.SLUG, "title": g.TITLE, "body": g.BODY.strip(), "sort": 1, "category": "basics", "audience": ["all"]})


def _go_live(api: Api) -> None:
    api("admin", "POST", "/api/go-live/defaults")
    for it in api("admin", "GET", "/api/go-live")["items"]:
        if it["code"] in ASSIGN:
            api("admin", "PUT", f"/api/go-live/items/{it['id']}", {"assignee_id": api.ids[ASSIGN[it["code"]]]})


# ---------------------------------------------------------------- 清空


def wipe() -> None:
    """清空資料庫與檔案，保留管理員的帳號與密碼。執行前要先停止 worker、line 與後端（deploy/trial.sh 會處理）。"""
    require_trial()
    from app.db import Base, SessionLocal, engine
    from app.main import init_db
    from app.models import User

    root = _files_root()
    keep = ("password_hash", "must_change_password", "email", "display_name", "department")
    name = get_settings().admin_username
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.username == name))
        saved = {k: getattr(u, k) for k in keep} if u else {}
    if engine.dialect.name == "postgresql":
        with engine.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE"))
            c.execute(text("CREATE SCHEMA public"))
        engine.dispose()
    else:
        Base.metadata.drop_all(engine)
        with engine.begin() as c:
            c.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    for p in root.iterdir() if root.is_dir() else []:
        if p.name != "lost+found":  # 獨立磁碟的系統資料夾
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    _clear_queue()
    init_db()
    if saved:
        with SessionLocal() as db:
            u = db.scalar(select(User).where(User.username == name))
            for k, v in saved.items():
                setattr(u, k, v)
            db.commit()


def _files_root() -> Path:
    from app.storage import LocalStorage, get_storage

    st = get_storage()
    if not isinstance(st, LocalStorage):
        raise TrialError("試用機要使用本機檔案儲存（PDM_STORAGE_BACKEND=local），沒有清空任何資料")
    return st.root


def _clear_queue() -> None:
    """清掉還沒執行的背景工作，不然會處理到已經不存在的資料。"""
    s = get_settings()
    if s.task_mode == "celery":
        import redis

        redis.from_url(s.redis_url).flushdb()


# ---------------------------------------------------------------- 顯示


def accounts() -> list[dict]:
    from app.services import permissions

    job = {t["key"]: t["name"] for t in permissions.TEMPLATES}
    return [{"username": u, "name": n, "job": job[k]} for u, n, _, k, _ in PEOPLE]


def table(password: str) -> str:
    def pad(s: str, n: int) -> str:  # 中文字佔兩格
        return s + " " * (n - sum(2 if ord(ch) > 255 else 1 for ch in s))

    rows = [f"    {pad('帳號', 14)}{pad('姓名', 10)}職務", *(f"    {pad(a['username'], 14)}{pad(a['name'], 10)}{a['job']}" for a in accounts())]
    return "\n".join([*rows, "", f"    密碼（共用）：{password}"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="trial", description="試用資料（測試機用）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed", help="建立試用帳號與資料")
    r = sub.add_parser("reset", help="清空後重新建立")
    r.add_argument("--empty", action="store_true", help="清空後不建立試用資料")
    sub.add_parser("accounts", help="顯示試用帳號")
    a = ap.parse_args(argv)
    password = get_settings().trial_password
    try:
        require_trial()
        if a.cmd == "accounts":
            if not marker():
                raise TrialError("目前沒有試用資料。要建立請執行 ./trial.sh reset")
        elif a.cmd == "reset":
            print("清空資料")
            wipe()
            if a.empty:
                print("已清空。管理員帳號與密碼不變，其他帳號與資料都已刪除。")
                return 0
        if a.cmd != "accounts":
            seed(password)
            print("試用資料已建立")
        print(table(password))
        return 0
    except TrialError as e:
        print(f"錯誤：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
