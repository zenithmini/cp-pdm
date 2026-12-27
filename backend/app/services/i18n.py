"""多語系（P84）：對照詞庫、品名翻譯、出貨文件固定文字。

系統介面維持繁體中文；這裡只處理「對外文件」的英文與簡體中文。
品名選字順序：物件已確認的譯名 → 詞庫整句相符且已確認 → 簡中用 OpenCC 台灣正體轉簡體（自動）→ 原文（標 missing）。
AI 建議（suggested）不會直接用在出貨文件，要人工確認後才算數。
"""

import io
from functools import lru_cache

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Document, DocType, GlossaryTerm, Item, Machine, PurchasedPart, Translation, User, utcnow
from app.services import audit
from app.services.versioning import VersioningError

LANGS = {"zh-TW": "繁體中文", "en": "English", "zh-CN": "简体中文"}
TARGETS = ("en", "zh-CN")
KINDS = {"document": "文件", "item": "料號", "part": "外購件"}
CATEGORIES = {"part": "零件名稱", "term": "術語", "phrase": "片語／檢驗項目", "unit": "單位"}
STATUS_LABEL = {"": "未翻譯", "suggested": "AI 建議", "confirmed": "已確認"}
STATE_LABEL = {"confirmed": "已確認", "glossary": "詞庫", "auto": "自動轉簡體", "suggested": "AI 建議（未確認）", "missing": "缺翻譯"}
AI_BATCH = 50

# 出貨文件固定文字：繁中 → 英文；簡中一律由 OpenCC 轉換
LABELS: dict[str, str] = {
    "出廠合格證": "Certificate of Conformity",
    "機台序號": "Serial No.",
    "文件包編號": "Package No.",
    "機種": "Model",
    "客戶": "Customer",
    "訂單編號": "Order No.",
    "出貨日期": "Shipping Date",
    "組裝完成": "Assembly Completed",
    "組態凍結": "Configuration Frozen",
    "選配": "Options",
    "合格聲明": "Declaration of Conformity",
    "文件內容": "Contents",
    "項次": "No.",
    "內容": "Item",
    "說明": "Description",
    "品保核准": "QA Approval",
    "核准日期": "Approval Date",
    "出貨組態": "As-built Configuration",
    "階層": "Level",
    "圖號／料號": "Drawing / Part No.",
    "版次": "Rev.",
    "名稱": "Name",
    "數量": "Qty",
    "總數": "Total Qty",
    "單位": "Unit",
    "出廠檢驗紀錄": "Final Inspection Record",
    "組裝紀錄": "Assembly Record",
    "步驟": "Step",
    "檢查項目": "Check Item",
    "規格": "Specification",
    "實測": "Measured",
    "判定": "Result",
    "不適用": "N/A",
    "紀錄人": "Recorded by",
    "時間": "Time",
    "備註": "Remarks",
    "備品清單": "Spare Parts List",
    "類別": "Category",
    "建議數量": "Recommended Qty",
    "已安裝": "Installed",
    "第": "Page",
    "頁": "",
    "工單": "Work Order",
    "完成": "Completed",
    "未完成": "Not completed",
    "隨機文件": "Accompanying Documents",
    "合格證": "Certificate",
    "檢驗紀錄": "Inspection Records",
    "易損件": "Wear Parts",
    "保養耗材": "Maintenance Consumables",
    "關鍵備品": "Critical Spares",
    "建議備品": "Recommended Spares",
    "其他": "Others",
    "製表日期": "Date",
    "類型": "Type",
    "狀態": "Status",
    "供應商": "Vendor",
    "已發行": "Released",
    "未發行": "Not released",
    "外購件": "Purchased Part",
    "未對應": "Unresolved",
    "譯名": "Translation",
    "單價": "Unit Price",
    "金額": "Amount",
    "幣別": "Currency",
    "交期": "Lead Time",
    "合計": "Total",
    "備品報價單": "Spare Parts Quotation",
    "報價單號": "Quotation No.",
    "有效期限": "Valid Until",
    "出貨文件包": "Shipping Documents",
    "消耗品": "Consumables",
    "裝用量": "Qty per Machine",
    "交期（天）": "Lead Time (days)",
    "提醒": "Warnings",
    "機台": "Machines",
    "累計數量": "Total Qty",
    "報價明細": "Quotation Lines",
    "BOM": "BOM",
    "檔案清單": "File List",
    "圖號": "Drawing No.",
    "檔名（壓縮檔內）": "File Name (in ZIP)",
    "3D 模型": "3D Model",
    "2D 圖面": "2D Drawing",
    "設計規範": "Design Standard",
    "文書表單": "Form",
    "型錄": "Catalog",
    "計算書": "Calculation",
    "（循環參照）": "(circular reference)",
    "出貨組態清單": "As-built Configuration List",
    "出廠檢驗報告": "Final Inspection Report",
    "組裝紀錄摘要": "Assembly Record Summary",
    "凍結時間": "Frozen at",
    "文件": "Document",
    "紀錄": "Record",
    "檢查項": "Check Item",
    "完成人": "Completed by",
    "完成時間": "Completed at",
    "特採": "Deviation",
    "特採說明": "Deviation Note",
    "是": "Yes",
    "關鍵扭力與量測值": "Key Torque and Measurement Values",
    "沒有紀錄。": "No records.",
    "機種沒有設定備品。": "No spare parts defined for this model.",
    "更換週期（月）": "Interval (months)",
    "清單": "List",
    "個別文件": "Individual Files",
    "組裝與出廠檢驗紀錄": "Assembly and Inspection Records",
    "出貨精度檢驗報告": "Precision Inspection Report",
    "分度補償報告": "Indexing Compensation Report",
    "預壓調整紀錄": "Cam Preload Adjustment Record",
    "紀錄單號": "Record No.",
    "種類": "Type",
    "組裝": "Assembly",
    "回廠重調": "Re-adjustment (Service)",
    "調整中": "In Progress",
    "已接受": "Accepted",
    "偏心量": "Eccentricity",
    "壓力角": "Pressure Angle",
    "滾子節圓半徑": "Roller Pitch Radius",
    "量錶半徑": "Indicator Radius",
    "回合": "Round",
    "偏心套角度": "Eccentric Sleeve Angle",
    "軸向位置": "Axial Position",
    "背隙": "Backlash",
    "啟動扭矩": "Starting Torque",
    "最大": "max",
    "各位置差": "range over positions",
    "調整": "Adjusted by",
    "接受": "Accepted by",
    "各位置背隙": "Backlash at Positions",
    "輸入軸啟動扭矩": "Input Shaft Starting Torque",
    "輸出軸扭轉剛性": "Output Torsional Stiffness",
    "軸承摩擦扭矩": "Bearing Friction Torque",
    "試運轉溫升": "Running Temperature Rise",
    "夾緊與剎車測試報告": "Clamp and Brake Test Report",
    "測試單號": "Test No.",
    "出貨": "Shipment",
    "回廠複測": "Re-test (Service)",
    "測試中": "In Progress",
    "夾緊器": "Clamp",
    "設計扭矩": "Design Torque",
    "滑動扭矩": "Slip Torque",
    "安全係數": "Safety Factor",
    "角度偏移": "Angular Shift",
    "夾緊／釋放": "Clamp / Release",
    "供給壓力": "Supply Pressure",
    "壓降": "Pressure Drop",
    "保壓時間": "Hold Time",
    "保持扭矩": "Holding Torque",
    "滑動門檻": "Slip Threshold",
    "虛線": "dashed line",
    "測試": "Tested by",
    "液壓夾緊": "Hydraulic Clamp",
    "氣壓夾緊": "Pneumatic Clamp",
    "彈簧夾緊（油壓釋放）": "Spring Clamp (Hydraulic Release)",
    "電磁剎車": "Electromagnetic Brake",
    "潤滑加注紀錄與保養表": "Lubrication Record and Chart",
    "潤滑加注紀錄": "Lubrication Fill Record",
    "潤滑回廠檢查紀錄": "Lubrication Inspection Record",
    "潤滑保養表": "Lubrication Chart",
    "潤滑點": "Lubrication Point",
    "部位": "Location",
    "油品": "Lubricant",
    "批號": "Lot No.",
    "加注量": "Quantity",
    "替代品": "Alternatives",
    "加注方式": "Method",
    "換油週期": "Change Interval",
    "個月": "months",
    "或": "or",
    "首次": "First",
    "下次換油": "Next Oil Change",
    "下次換油日期": "Next Change Date",
    "下次換油時數": "Next Change Hours",
    "時間與運轉時數擇先到": "whichever comes first",
    "運轉時數": "Running Hours",
    "每日運轉時數": "Daily Running Hours",
    "填寫": "Recorded by",
    "外觀與油位": "Appearance / Level",
    "清淨度": "Cleanliness",
    "黏度變化": "Viscosity Change",
    "漏油": "Leakage",
    "否": "No",
    "組裝加注": "Assembly Fill",
    "出貨加注": "Shipping Fill",
    "換油": "Oil Change",
    "回廠檢查": "Service Inspection",
    "填寫中": "In Progress",
    "凸輪箱": "Cam Box",
    "主軸承": "Main Bearing",
    "滾子": "Rollers",
    "夾緊油壓": "Clamp Hydraulics",
    "油浴": "Oil Bath",
    "注油嘴": "Grease Nipple",
    "油氣": "Oil-Air",
    "油壓單元": "Hydraulic Unit",
    "正常": "Normal",
    "變深": "Darkened",
    "乳化": "Emulsified",
    "偏低": "Low",
    "偏高": "High",
    "換油週期以時間與運轉時數先到者為準；請使用指定油品或替代品，不同油品不可混用。": "Change the oil at the interval or running hours, whichever comes first. Use only the specified lubricant or its alternatives, and do not mix different lubricants.",  # noqa: E501
    "補償單號": "Compensation No.",
    "控制器": "Controller",
    "補償間隔": "Compensation Interval",
    "檢出單位": "Detection Unit",
    "補償前": "Before Compensation",
    "預估": "Predicted",
    "補償後再驗": "Re-test after Compensation",
    "補償點": "Point",
    "角度": "Angle",
    "修正量": "Correction",
    "反向間隙補償": "Backlash Compensation",
    "倍率": "magnification",
    "寫入控制器前請依控制器手冊確認軸號、補償點編號、單位與正負號。": "Before loading into the controller, confirm the axis number, compensation point numbers, units and sign according to the controller manual.",
    "產生": "Prepared by",
    "寫入參數": "Written to Parameters",
    "雙向平均": "bidirectional mean",
    "已寫入參數": "Written",
    "已再驗": "Verified",
    "平均": "Mean",
    "檢驗單號": "Report No.",
    "檢驗日期": "Inspection Date",
    "環境溫度": "Ambient Temperature",
    "量具": "Instrument",
    "型號": "Model No.",
    "序號": "Serial No.",
    "校正有效日": "Calibration Due",
    "已過期": "expired",
    "校正已過期": "calibration expired",
    "分度精度": "Indexing Accuracy",
    "幾何精度": "Geometric Accuracy",
    "背隙與剛性": "Backlash and Stiffness",
    "運轉測試": "Running Test",
    "項目": "Item",
    "標準": "Standard",
    "容許值": "Tolerance",
    "次往返": "runs",
    "正向": "Forward",
    "反向": "Reverse",
    "偏差": "Deviation",
    "目標": "Target",
    "感測器": "Sensor",
    "溫升": "Temperature Rise",
    "最高溫度": "Max. Temperature",
    "最後 30 分鐘變化": "Change in Last 30 min",
    "草稿": "DRAFT",
    "檢驗": "Inspected by",
    "核准": "Approved by",
    "合格": "Pass",
    "不合格": "Fail",
    "量測中": "In Progress",
    "待核准": "Pending Approval",
    "已核准": "Approved",
    "已作廢": "Cancelled",
    "精度檢驗報告": "Precision Inspection Report",
    "分度定位與重複精度": "Indexing Positioning Accuracy and Repeatability",
    "轉台面端面偏轉": "Table Face Axial Runout",
    "中心孔徑向偏轉": "Center Bore Radial Runout",
    "工作台面平面度": "Table Surface Flatness",
    "T 型槽與基準面平行度": "Parallelism of T-slot to Reference Surface",
    "傾斜軸對轉台軸垂直度": "Squareness of Tilt Axis to Rotary Axis",
    "背隙（未夾緊）": "Backlash (Unclamped)",
    "扭轉剛性": "Torsional Stiffness",
    "夾緊保持扭矩": "Clamping Holding Torque",
    "空轉溫升": "Temperature Rise at Idle Running",
    "噪音": "Noise Level",
    "軸承座": "Bearing Housing",
    "馬達": "Motor",
    "本機台已依本公司作業指導書完成組裝與出廠檢驗，檢驗結果符合規格，特此證明。":
        "This machine has been assembled and has passed final inspection in accordance with our work instructions. "
        "The results conform to the specifications.",
}


def fail(status: int, message: str):
    raise VersioningError(status, message)


@lru_cache(maxsize=1)
def _cc():
    from opencc import OpenCC

    return OpenCC("tw2sp")


def to_cn(text: str) -> str:
    """台灣正體 → 簡體（含常用詞彙，例：程式→程序、資料→数据）。"""
    return _cc().convert(text) if text else text


def check_lang(lang: str | None, allow_tw: bool = False) -> str:
    lang = lang or ""
    ok = (*TARGETS, "zh-TW") if allow_tw else TARGETS
    if lang not in ok:
        fail(422, "語言只能是 " + "、".join(ok))
    return lang


def both(t: str, zh: str, sep: str = "／") -> str:
    return zh if not t or t == zh else f"{t}{sep}{zh}"


def label(zh: str, lang: str, bilingual: bool = False) -> str:
    """出貨文件固定文字。"""
    if lang == "zh-TW":
        return zh
    t = LABELS.get(zh, "") if lang == "en" else to_cn(zh)
    if not t:
        t = zh if lang == "en" else to_cn(zh)
    return both(t, zh) if bilingual else t


YELLOW = "FFF2CC"


def localize_table(
    db: Session, lang: str, bilingual: bool, header: list[str], rows: list[list], widths: list[float], name_col: int,
    refs: list[tuple[str, int | None] | None], label_cols: tuple = (),
) -> tuple[list[str], list[list], list[float], list[int]]:
    """Excel 匯出用：表頭與固定文字翻譯；名稱欄換成譯名（雙語時在名稱後面多一欄譯名）。
    回傳（表頭, 列, 欄寬, 缺譯名的列號〔從 0 起〕），缺譯名的保留中文，由呼叫端標黃。"""
    if lang == "zh-TW":
        return header, rows, widths, []
    tr = Translator(db, lang)
    head = [label(h, lang, bilingual) for h in header]
    out, yellow = [], []
    for i, (r, ref) in enumerate(zip(rows, refs)):
        r = list(r)
        for c in label_cols:
            if isinstance(r[c], str) and r[c]:
                r[c] = label(r[c], lang)
        zh = r[name_col]
        t = ""
        if ref is not None and isinstance(zh, str) and zh:
            t, state = tr.resolve(ref[0], ref[1], zh)
            if state == "missing":
                t = "" if bilingual else zh
                yellow.append(i)
        elif isinstance(zh, str) and zh:
            t = label(zh, lang)
        if bilingual:
            r.insert(name_col + 1, t)
        else:
            r[name_col] = t
        out.append(r)
    widths = list(widths)
    if bilingual:
        head.insert(name_col + 1, f"{label('名稱', lang)} ({LANGS[lang]})")
        widths.insert(name_col + 1, max(widths[name_col], 30))
    return head, out, widths, yellow


def mark_yellow(ws, yellow: list[int], col: int, header_rows: int = 1) -> None:
    from openpyxl.styles import PatternFill

    fill = PatternFill("solid", fgColor=YELLOW)
    for i in yellow:
        ws.cell(row=header_rows + 1 + i, column=col + 1).fill = fill


def export_lang(lang: str | None, bilingual) -> tuple[str, bool]:
    """匯出參數：lang 空白或 zh-TW 表示中文；bilingual 只對外語有效。"""
    lang = lang or "zh-TW"
    if lang not in LANGS:
        fail(422, "語言只能是 zh-TW、en、zh-CN")
    return lang, bool(bilingual) and lang != "zh-TW"


# ---------------------------------------------------------------- 物件鍵


def doc_key(db: Session, doc: Document, items: dict | None = None) -> tuple[str, int]:
    """同圖號的 3D、2D 共用料號的譯名：有料號就存在料號上，沒有才存在文件本身。"""
    if doc.doc_number:
        if items is not None and doc.doc_number in items:
            iid = items[doc.doc_number]
        else:
            iid = db.scalar(select(Item.id).where(Item.number == doc.doc_number))
            if items is not None:
                items[doc.doc_number] = iid
        if iid:
            return "item", iid
    return "document", doc.id


def _items_for(db: Session, numbers: set[str]) -> dict[str, int | None]:
    out: dict[str, int | None] = {n: None for n in numbers}
    if numbers:
        for iid, num in db.execute(select(Item.id, Item.number).where(Item.number.in_(numbers))):
            out[num] = iid
    return out


def _ref(db: Session, kind: str, ref_id: int):
    if kind not in KINDS:
        fail(422, "類型只能是 document、item、part")
    model = {"document": Document, "item": Item, "part": PurchasedPart}[kind]
    obj = db.get(model, ref_id)
    if not obj:
        fail(404, f"找不到{KINDS[kind]}")
    return obj


def _zh_of(obj) -> str:
    return obj.title if isinstance(obj, Document) else obj.name


def _number_of(obj) -> str:
    if isinstance(obj, Document):
        return obj.full_number
    return obj.number if isinstance(obj, Item) else obj.part_number


# ---------------------------------------------------------------- 選字


class Translator:
    """產生一份文件時用：快取詞庫與物件譯名，順便記錄缺翻譯的品名。"""

    def __init__(self, db: Session, lang: str, bilingual: bool = False):
        self.db = db
        self.lang = lang
        self.bilingual = bilingual and lang != "zh-TW"
        self.missing: dict[tuple, str] = {}
        self.phrase_missing: set[str] = set()
        self.used: dict[tuple, str] = {}
        self._items: dict[str, int | None] = {}
        self._obj: dict[tuple, Translation | None] = {}
        self._gl: dict[str, str] | None = None

    # 詞庫只取已確認的
    def glossary(self) -> dict[str, str]:
        if self._gl is None:
            self._gl = {}
            if self.lang in TARGETS:
                col, st = (GlossaryTerm.en, GlossaryTerm.en_status) if self.lang == "en" else (GlossaryTerm.zh_cn, GlossaryTerm.cn_status)
                for zh, t in self.db.execute(select(GlossaryTerm.zh, col).where(st == "confirmed", col != "")):
                    self._gl[zh.strip()] = t
        return self._gl

    def _translation(self, kind: str, ref_id: int) -> Translation | None:
        key = (kind, ref_id)
        if key not in self._obj:
            self._obj[key] = self.db.scalar(
                select(Translation).where(Translation.kind == kind, Translation.ref_id == ref_id, Translation.lang == self.lang)
            )
        return self._obj[key]

    def key(self, kind: str, ref_id: int | None, number: str = "") -> tuple[str, int] | None:
        if not ref_id or kind not in KINDS:
            return None
        if kind == "document":
            doc = self.db.get(Document, ref_id)
            return doc_key(self.db, doc, self._items) if doc else None
        return kind, ref_id

    def resolve(self, kind: str, ref_id: int | None, zh: str) -> tuple[str, str]:
        """回傳（譯名, 狀態）；狀態 confirmed／glossary／auto／missing。zh-TW 一律回原文。"""
        if self.lang == "zh-TW" or not zh:
            return zh, "confirmed"
        k = self.key(kind, ref_id)
        if k:
            t = self._translation(*k)
            if t and t.status == "confirmed" and t.text:
                return t.text, "confirmed"
        g = self.glossary().get(zh.strip())
        if g:
            return g, "glossary"
        if self.lang == "zh-CN":
            return to_cn(zh), "auto"
        return zh, "missing"

    def name(self, kind: str, ref_id: int | None, zh: str, sep: str = "／") -> str:
        t, state = self.resolve(kind, ref_id, zh)
        if state == "missing":
            self.missing[(kind, ref_id or 0, zh)] = zh
            return zh
        self.used[(kind, ref_id or 0, zh)] = t
        return both(t, zh, sep) if self.bilingual else t

    def phrase(self, zh: str, sep: str = "／") -> str:
        """檢驗項目、步驟標題、單位等：詞庫整句相符；簡中再用 OpenCC。缺的不擋核准，只列出提醒。"""
        if self.lang == "zh-TW" or not zh:
            return zh
        t = self.glossary().get(zh.strip()) or (LABELS.get(zh.strip(), "") if self.lang == "en" else "")
        if not t:
            if self.lang == "zh-CN":
                t = to_cn(zh)
            else:
                self.phrase_missing.add(zh)
                return zh
        return both(t, zh, sep) if self.bilingual else t

    def label(self, zh: str) -> str:
        return label(zh, self.lang, self.bilingual)


# ---------------------------------------------------------------- 詞庫


def term_out(t: GlossaryTerm) -> dict:
    return {
        "id": t.id,
        "zh": t.zh,
        "en": t.en,
        "zh_cn": t.zh_cn,
        "en_status": t.en_status,
        "cn_status": t.cn_status,
        "category": t.category,
        "category_label": CATEGORIES.get(t.category, t.category),
        "note": t.note,
        "updated_by": t.updated_by.display_name if t.updated_by else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


def list_terms(db: Session, q: str = "", category: str = "", status: str = "", lang: str = "") -> list[GlossaryTerm]:
    stmt = select(GlossaryTerm).order_by(GlossaryTerm.category, GlossaryTerm.zh)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(GlossaryTerm.zh.ilike(like), GlossaryTerm.en.ilike(like), GlossaryTerm.zh_cn.ilike(like)))
    if category:
        stmt = stmt.where(GlossaryTerm.category == category)
    cols = {"en": [GlossaryTerm.en_status], "zh-CN": [GlossaryTerm.cn_status]}.get(lang, [GlossaryTerm.en_status, GlossaryTerm.cn_status])
    if status == "todo":
        stmt = stmt.where(or_(*[c != "confirmed" for c in cols]))
    elif status in ("suggested", "confirmed"):
        stmt = stmt.where(or_(*[c == status for c in cols]))
    return list(db.scalars(stmt))


def _clean_term(data: dict, term: GlossaryTerm | None = None) -> dict:
    out: dict = {}
    if "zh" in data or term is None:
        zh = (data.get("zh") or "").strip()
        if not zh:
            fail(422, "請填中文原文")
        out["zh"] = zh[:255]
    for f in ("en", "zh_cn"):
        if f in data:
            out[f] = (data.get(f) or "").strip()[:500]
    if "category" in data:
        cat = data.get("category") or "term"
        if cat not in CATEGORIES:
            fail(422, "類別只能是 " + "、".join(CATEGORIES))
        out["category"] = cat
    if "note" in data:
        out["note"] = (data.get("note") or "").strip()
    for f in ("en_status", "cn_status"):
        if f in data:
            st = data.get(f) or ""
            if st not in STATUS_LABEL:
                fail(422, "狀態只能是 suggested 或 confirmed")
            out[f] = st
    return out


def _settle_status(t: GlossaryTerm, data: dict, changed: set[str]) -> None:
    """改了譯文卻沒指定狀態：視為人工輸入，直接確認；清空譯文則回到未翻。"""
    for f, st in (("en", "en_status"), ("zh_cn", "cn_status")):
        if not getattr(t, f):
            setattr(t, st, "")
        elif f in changed and st not in data:
            setattr(t, st, "confirmed")


def create_term(db: Session, user: User, data: dict) -> GlossaryTerm:
    v = _clean_term(data)
    if db.scalar(select(GlossaryTerm.id).where(GlossaryTerm.zh == v["zh"])):
        fail(409, f"詞庫已有「{v['zh']}」")
    t = GlossaryTerm(updated_by_id=user.id, **{"category": "term", **v})
    _settle_status(t, data, {f for f in ("en", "zh_cn") if f in v})
    db.add(t)
    db.flush()
    audit.log(db, user, "glossary.create", "glossary_term", t.id, summary=t.zh)
    return t


def load_term(db: Session, tid: int) -> GlossaryTerm:
    t = db.get(GlossaryTerm, tid)
    if not t:
        fail(404, "找不到這個詞")
    return t


def update_term(db: Session, user: User, t: GlossaryTerm, data: dict) -> GlossaryTerm:
    v = _clean_term(data, t)
    if "zh" in v and v["zh"] != t.zh and db.scalar(select(GlossaryTerm.id).where(GlossaryTerm.zh == v["zh"], GlossaryTerm.id != t.id)):
        fail(409, f"詞庫已有「{v['zh']}」")
    changed = {f for f in ("en", "zh_cn") if f in v and v[f] != getattr(t, f)}
    for k, val in v.items():
        setattr(t, k, val)
    _settle_status(t, data, changed)
    t.updated_by_id = user.id
    t.updated_at = utcnow()
    audit.log(db, user, "glossary.update", "glossary_term", t.id, summary=t.zh)
    return t


def delete_term(db: Session, user: User, t: GlossaryTerm) -> None:
    audit.log(db, user, "glossary.delete", "glossary_term", t.id, summary=t.zh)
    db.delete(t)


def confirm_terms(db: Session, user: User, ids: list[int], lang: str) -> int:
    lang = check_lang(lang)
    f, st = ("en", "en_status") if lang == "en" else ("zh_cn", "cn_status")
    n = 0
    for t in db.scalars(select(GlossaryTerm).where(GlossaryTerm.id.in_(ids or [0]))):
        if getattr(t, f) and getattr(t, st) != "confirmed":
            setattr(t, st, "confirmed")
            t.updated_by_id = user.id
            n += 1
    audit.log(db, user, "glossary.confirm", "glossary_term", None, summary=f"{lang} {n} 筆")
    return n


GLOSSARY_HEADER = ["中文", "英文", "英文狀態", "簡體", "簡體狀態", "類別", "備註"]


def export_terms(db: Session) -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    wb = Workbook()
    rows = [
        [t.zh, t.en, STATUS_LABEL[t.en_status or ""], t.zh_cn, STATUS_LABEL[t.cn_status or ""], CATEGORIES.get(t.category, t.category), t.note]
        for t in list_terms(db)
    ]
    _sheet(wb, "對照詞庫", GLOSSARY_HEADER, rows, [24, 32, 10, 24, 10, 14, 30], first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _status_in(v, has_text: bool, default: str) -> str:
    s = str(v or "").strip()
    rev = {lbl: k for k, lbl in STATUS_LABEL.items()}
    st = rev.get(s, s if s in STATUS_LABEL else default) if s else default
    return st if has_text else ""


def import_terms(db: Session, user: User, data: bytes) -> dict:
    """Excel 匯入：以中文原文為準，新增或更新；狀態欄空白時視為已確認（人工整理過的檔案）。"""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        fail(422, "無法讀取 Excel 檔")
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        fail(422, "檔案是空的")
    head = [str(c or "").strip() for c in rows[0]]
    if "中文" not in head:
        fail(422, "第一列要有「中文」欄位")
    idx = {h: i for i, h in enumerate(head)}
    cat_rev = {v: k for k, v in CATEGORIES.items()}

    def cell(r, h):
        i = idx.get(h)
        return "" if i is None or i >= len(r) or r[i] is None else str(r[i]).strip()

    created = updated = 0
    for r in rows[1:]:
        zh = cell(r, "中文")
        if not zh:
            continue
        en, cn = cell(r, "英文"), cell(r, "簡體")
        t = db.scalar(select(GlossaryTerm).where(GlossaryTerm.zh == zh[:255]))
        if not t:
            t = GlossaryTerm(zh=zh[:255], category="term")
            db.add(t)
            created += 1
        else:
            updated += 1
        if "英文" in idx:
            t.en = en[:500]
            t.en_status = _status_in(cell(r, "英文狀態"), bool(en), "confirmed")
        if "簡體" in idx:
            t.zh_cn = cn[:500]
            t.cn_status = _status_in(cell(r, "簡體狀態"), bool(cn), "confirmed")
        cat = cell(r, "類別")
        if cat:
            t.category = cat_rev.get(cat, cat if cat in CATEGORIES else "term")
        if "備註" in idx:
            t.note = cell(r, "備註")
        t.updated_by_id = user.id
    db.flush()
    audit.log(db, user, "glossary.import", "glossary_term", None, summary=f"新增 {created}、更新 {updated}")
    return {"created": created, "updated": updated}


# ---------------------------------------------------------------- 品名翻譯工作台


def _scope_entries(db: Session, scope: str) -> list[tuple[str, int, str, str]]:
    """回傳（kind, id, 圖號／料號, 中文品名），已依料號合併同圖號的 3D／2D。"""
    raw: list[tuple[str, int]] = []
    if scope.startswith("model:"):
        from app.services import bom

        try:
            doc = db.get(Document, int(scope[6:]))
        except ValueError:
            doc = None
        if not doc or not doc.latest_version:
            fail(404, "找不到機種")
        raw.append(("document", doc.id))
        tree = bom.expand(db, doc, levels=0)
        for n in bom.iter_nodes(tree["lines"]):
            if n["kind"] == "document":
                raw.append(("document", n["document"]["id"]))
            elif n["kind"] == "part":
                raw.append(("part", n["part"]["id"]))
    elif scope.startswith("machine:"):
        from app.services import spares

        m = db.scalar(select(Machine).where(Machine.serial == scope[8:]))
        if not m:
            fail(404, "找不到機台")
        for ln in m.config_lines:
            if ln.kind == "document" and ln.document_id:
                raw.append(("document", ln.document_id))
            elif ln.kind == "part" and ln.part_id:
                raw.append(("part", ln.part_id))
        if m.model_document_id:
            raw.append(("document", m.model_document_id))
            try:
                for ln in spares.machine_spares(db, m)["lines"]:
                    raw.append((ln["kind"], ln["id"]))
            except VersioningError:
                pass
    elif scope in ("", "all"):
        raw += [("item", i) for i in db.scalars(select(Item.id))]
        raw += [("part", i) for i in db.scalars(select(PurchasedPart.id))]
        sub = select(Item.number)
        raw += [
            ("document", i)
            for i in db.scalars(
                select(Document.id).where(Document.doc_type == DocType.model_3d, or_(Document.doc_number.is_(None), Document.doc_number.not_in(sub)))
            )
        ]
    else:
        fail(422, "範圍只能是 all、model:<機種文件 id>、machine:<機台序號>")

    docs = {d.id: d for d in db.scalars(select(Document).where(Document.id.in_({i for k, i in raw if k == "document"} or {0})))}
    items_map = _items_for(db, {d.doc_number for d in docs.values() if d.doc_number})
    seen: dict[tuple[str, int], tuple[str, int, str, str]] = {}
    item_ids, part_ids = set(), set()
    for kind, rid in raw:
        if kind == "document":
            d = docs.get(rid)
            if not d:
                continue
            k = doc_key(db, d, items_map)
            if k[0] == "item":
                item_ids.add(k[1])
                seen.setdefault(k, None)
            else:
                seen.setdefault(k, ("document", d.id, d.full_number, d.title))
        elif kind == "item":
            item_ids.add(rid)
            seen.setdefault(("item", rid), None)
        elif kind == "part":
            part_ids.add(rid)
            seen.setdefault(("part", rid), None)
    for it in db.scalars(select(Item).where(Item.id.in_(item_ids or {0}))):
        seen[("item", it.id)] = ("item", it.id, it.number, it.name)
    for p in db.scalars(select(PurchasedPart).where(PurchasedPart.id.in_(part_ids or {0}))):
        seen[("part", p.id)] = ("part", p.id, p.part_number, p.name)
    return [v for v in seen.values() if v]


def _state(tr: Translator, t: Translation | None, zh: str) -> tuple[str, str]:
    """工作台與小卡片的狀態：confirmed／glossary／suggested／auto／missing，以及出貨文件實際會用的譯名。"""
    if t and t.status == "confirmed" and t.text:
        return "confirmed", t.text
    g = tr.glossary().get(zh.strip())
    if g:
        return "glossary", g
    if t and t.text:
        return "suggested", t.text
    if tr.lang == "zh-CN":
        return "auto", to_cn(zh)
    return "missing", ""


def workbench(db: Session, lang: str, scope: str = "all", status: str = "", q: str = "", limit: int = 1000) -> dict:
    lang = check_lang(lang)
    entries = _scope_entries(db, scope or "all")
    if q:
        ql = q.strip().lower()
        entries = [e for e in entries if ql in e[2].lower() or ql in e[3].lower()]
    trs: dict[tuple, Translation] = {}
    for kind in KINDS:
        ids = [e[1] for e in entries if e[0] == kind]
        if ids:
            for t in db.scalars(select(Translation).where(Translation.kind == kind, Translation.lang == lang, Translation.ref_id.in_(ids))):
                trs[(kind, t.ref_id)] = t
    tr = Translator(db, lang)
    rows = []
    counts = {s: 0 for s in STATE_LABEL}
    for kind, rid, number, zh in entries:
        t = trs.get((kind, rid))
        state, eff = _state(tr, t, zh)
        counts[state] += 1
        rows.append(
            {
                "kind": kind,
                "kind_label": KINDS[kind],
                "id": rid,
                "number": number,
                "zh": zh,
                "text": t.text if t else "",
                "status": t.status if t else "",
                "source": t.source if t else "",
                "state": state,
                "state_label": STATE_LABEL[state],
                "effective": eff,
                "updated_by": t.updated_by.display_name if t and t.updated_by else None,
                "updated_at": t.updated_at.isoformat() if t and t.updated_at else None,
            }
        )
    if status == "todo":
        rows = [r for r in rows if r["state"] in ("missing", "suggested", "auto")]
    elif status in STATE_LABEL:
        rows = [r for r in rows if r["state"] == status]
    rows.sort(key=lambda r: (r["state"] in ("confirmed", "glossary"), r["number"]))
    return {"lang": lang, "scope": scope or "all", "counts": counts, "total": len(entries), "rows": rows[:limit], "truncated": len(rows) > limit}


def _get_tr(db: Session, kind: str, ref_id: int, lang: str) -> Translation | None:
    return db.scalar(select(Translation).where(Translation.kind == kind, Translation.ref_id == ref_id, Translation.lang == lang))


def set_translation(
    db: Session, user: User, kind: str, ref_id: int, lang: str, text: str, status: str, source: str = "manual"
) -> Translation | None:
    """寫入一筆譯名；text 空白時刪除。"""
    text = (text or "").strip()[:500]
    if status not in ("suggested", "confirmed"):
        fail(422, "狀態只能是 suggested 或 confirmed")
    t = _get_tr(db, kind, ref_id, lang)
    if not text:
        if t:
            db.delete(t)
        return None
    if not t:
        t = Translation(kind=kind, ref_id=ref_id, lang=lang)
        db.add(t)
    t.text, t.status, t.source, t.updated_by_id, t.updated_at = text, status, source, user.id, utcnow()
    return t


def _canonical(db: Session, kind: str, ref_id: int) -> tuple[str, int, object]:
    obj = _ref(db, kind, ref_id)
    if kind == "document":
        k = doc_key(db, obj)
        if k[0] == "item":
            return "item", k[1], db.get(Item, k[1])
    return kind, ref_id, obj


def save_batch(db: Session, user: User, lang: str, items: list[dict], confirm: bool = False) -> int:
    lang = check_lang(lang)
    n = 0
    for x in items or []:
        kind, rid, _ = _canonical(db, x.get("kind", ""), int(x.get("id") or 0))
        status = "confirmed" if confirm or x.get("confirm") else x.get("status") or "confirmed"
        set_translation(db, user, kind, rid, lang, x.get("text", ""), status, x.get("source") or "manual")
        n += 1
    db.flush()
    audit.log(db, user, "translation.save", "translation", None, summary=f"{lang} {n} 筆")
    return n


def confirm_batch(db: Session, user: User, lang: str, items: list[dict]) -> int:
    """確認：已有 AI 建議的直接確認；用詞庫或自動轉簡體的，寫成物件自己的已確認譯名。"""
    lang = check_lang(lang)
    tr = Translator(db, lang)
    n = 0
    for x in items or []:
        kind, rid, obj = _canonical(db, x.get("kind", ""), int(x.get("id") or 0))
        t = _get_tr(db, kind, rid, lang)
        if t and t.text:
            if t.status != "confirmed":
                t.status, t.updated_by_id, t.updated_at = "confirmed", user.id, utcnow()
                n += 1
            continue
        text, state = tr.resolve(kind, rid, _zh_of(obj))
        if state in ("glossary", "auto"):
            set_translation(db, user, kind, rid, lang, text, "confirmed", "glossary" if state == "glossary" else "manual")
            n += 1
    db.flush()
    audit.log(db, user, "translation.confirm", "translation", None, summary=f"{lang} {n} 筆")
    return n


def object_out(db: Session, kind: str, ref_id: int) -> dict:
    ckind, cid, obj = _canonical(db, kind, ref_id)
    zh = _zh_of(obj)
    langs = {}
    for lang in TARGETS:
        t = _get_tr(db, ckind, cid, lang)
        state, eff = _state(Translator(db, lang), t, zh)
        langs[lang] = {
            "text": t.text if t else "",
            "status": t.status if t else "",
            "source": t.source if t else "",
            "state": state,
            "state_label": STATE_LABEL[state],
            "effective": eff,
            "updated_by": t.updated_by.display_name if t and t.updated_by else None,
        }
    return {"kind": ckind, "id": cid, "kind_label": KINDS[ckind], "number": _number_of(obj), "zh": zh, "langs": langs, "shared": ckind != kind}


def put_object(db: Session, user: User, kind: str, ref_id: int, data: dict) -> dict:
    ckind, cid, _ = _canonical(db, kind, ref_id)
    for lang in TARGETS:
        v = data.get(lang)
        if v is None:
            continue
        set_translation(db, user, ckind, cid, lang, v.get("text", ""), v.get("status") or "confirmed")
    db.flush()
    audit.log(db, user, "translation.update", ckind, cid, summary="多語品名")
    return object_out(db, ckind, cid)


def export_rows(db: Session, lang: str, scope: str, status: str = "") -> bytes:
    from openpyxl import Workbook

    from app.services.ecn_effectivity import _sheet

    wb_data = workbench(db, lang, scope, status, limit=100000)
    wb = Workbook()
    rows = [[r["kind"], r["id"], r["number"], r["zh"], r["text"] or r["effective"], r["state_label"]] for r in wb_data["rows"]]
    _sheet(wb, f"品名翻譯 {lang}", ["類型", "ID", "圖號／料號", "中文", "譯名", "狀態"], rows, [10, 8, 22, 32, 40, 16], first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_rows(db: Session, user: User, lang: str, data: bytes) -> dict:
    """匯入外部翻譯：依「類型＋ID」寫回；狀態欄為「已確認」才確認，否則存成建議。"""
    from openpyxl import load_workbook

    lang = check_lang(lang)
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        fail(422, "無法讀取 Excel 檔")
    rows = list(wb.worksheets[0].iter_rows(values_only=True))
    if not rows or "譯名" not in [str(c or "") for c in rows[0]]:
        fail(422, "第一列要有「類型」「ID」「譯名」欄位")
    head = [str(c or "").strip() for c in rows[0]]
    ix = {h: i for i, h in enumerate(head)}
    n = skipped = 0
    for r in rows[1:]:
        try:
            kind, rid = str(r[ix["類型"]] or "").strip(), int(r[ix["ID"]])
        except (KeyError, TypeError, ValueError, IndexError):
            skipped += 1
            continue
        text = str(r[ix["譯名"]] or "").strip() if ix["譯名"] < len(r) else ""
        st = str(r[ix["狀態"]] or "") if "狀態" in ix and ix["狀態"] < len(r) else ""
        if kind not in KINDS or not text:
            skipped += 1
            continue
        try:
            ckind, cid, _ = _canonical(db, kind, rid)
        except VersioningError:
            skipped += 1
            continue
        set_translation(db, user, ckind, cid, lang, text, "confirmed" if st.startswith("已確認") or st == "詞庫" else "suggested", "import")
        n += 1
    db.flush()
    audit.log(db, user, "translation.import", "translation", None, summary=f"{lang} {n} 筆")
    return {"saved": n, "skipped": skipped}


# ---------------------------------------------------------------- AI 建議


def _ai(db: Session, user: User, lang: str, texts: list[str]) -> dict:
    """回傳 {"map": {中文: 譯文}} 或 {"manual": {...}}。"""
    from app.services.ai.providers import ManualPrompt
    from app.services.ai.run import obj, run

    tr = Translator(db, lang)
    gl = tr.glossary()
    hints = [f"{zh} = {t}" for zh, t in gl.items() if any(zh in x for x in texts)][:80]
    target = "English" if lang == "en" else "简体中文（中国大陆用语）"
    system = (
        "你是機械產業的技術翻譯，公司產品是滾齒凸輪轉台（四軸、五軸轉台）與搖擺頭，"
        f"要把台灣繁體中文的零件名稱、檢驗項目翻成 {target}。"
        "用業界慣用的機械術語，零件名稱簡潔、不加解釋；圖號、型號、規格數字照原樣保留。"
        + ("英文用 Title Case。" if lang == "en" else "")
        + ("\n請依照下列已確認的術語翻譯：\n" + "\n".join(hints) if hints else "")
        + "\n每一筆都要回傳，zh 欄位照抄原文。"
    )
    body = "請翻譯下列項目（一行一筆）：\n" + "\n".join(texts)
    row = obj({"zh": {"type": "string", "description": "原文"}, "text": {"type": "string", "description": "譯文"}})
    schema = obj({"items": {"type": "array", "items": row}})
    try:
        res = run(db, user, "translate", system, [{"kind": "text", "text": body}], schema=schema, max_tokens=4000, data=["drawing"])
    except ManualPrompt as m:
        from app.services.ai.qa import manual_payload

        return {"manual": manual_payload(m, "translate", {"lang": lang})}
    out = {}
    for x in (res.data or {}).get("items") or []:
        zh, t = str(x.get("zh") or "").strip(), str(x.get("text") or "").strip()
        if zh and t:
            out[zh] = t[:500]
    return {"map": out}


def suggest_names(db: Session, user: User, lang: str, items: list[dict]) -> dict:
    lang = check_lang(lang)
    if not items:
        fail(422, "請選擇要翻譯的項目")
    if len(items) > AI_BATCH:
        fail(422, f"每次最多 {AI_BATCH} 筆")
    targets = []
    for x in items:
        kind, rid, ob = _canonical(db, x.get("kind", ""), int(x.get("id") or 0))
        targets.append((kind, rid, _zh_of(ob)))
    res = _ai(db, user, lang, sorted({z for _, _, z in targets}))
    if "manual" in res:
        return {"saved": 0, "manual": res["manual"]}
    n = 0
    for kind, rid, zh in targets:
        t = res["map"].get(zh)
        cur = _get_tr(db, kind, rid, lang)
        if t and not (cur and cur.status == "confirmed"):
            set_translation(db, user, kind, rid, lang, t, "suggested", "ai")
            n += 1
    db.commit()
    return {"saved": n, "missing": len(targets) - n}


def suggest_terms(db: Session, user: User, lang: str, ids: list[int]) -> dict:
    lang = check_lang(lang)
    if not ids:
        fail(422, "請選擇要翻譯的詞")
    if len(ids) > AI_BATCH:
        fail(422, f"每次最多 {AI_BATCH} 筆")
    terms = list(db.scalars(select(GlossaryTerm).where(GlossaryTerm.id.in_(ids))))
    res = _ai(db, user, lang, [t.zh for t in terms])
    if "manual" in res:
        return {"saved": 0, "manual": res["manual"]}
    f, st = ("en", "en_status") if lang == "en" else ("zh_cn", "cn_status")
    n = 0
    for t in terms:
        v = res["map"].get(t.zh)
        if v and getattr(t, st) != "confirmed":
            setattr(t, f, v)
            setattr(t, st, "suggested")
            t.updated_by_id = user.id
            n += 1
    db.commit()
    return {"saved": n, "missing": len(terms) - n}


# ---------------------------------------------------------------- 出貨用：缺翻譯統計


def machine_gaps(db: Session, m: Machine, lang: str) -> dict:
    """機台的出貨組態與備品清單，有多少品名缺確認譯名（簡中自動轉換不算缺）。"""
    if lang == "zh-TW":
        return {"missing": 0, "suggested": 0, "total": 0, "samples": []}
    wb = workbench(db, lang, f"machine:{m.serial}", limit=100000)
    miss = [r for r in wb["rows"] if r["state"] in ("missing", "suggested")]
    return {
        "missing": sum(1 for r in miss if r["state"] == "missing"),
        "suggested": sum(1 for r in miss if r["state"] == "suggested"),
        "total": wb["total"],
        "samples": [f"{r['number']} {r['zh']}" for r in miss[:5]],
        "fingerprint": sorted(f"{r['kind']}:{r['id']}={r['effective']}" for r in wb["rows"]),
    }
