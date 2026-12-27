"""對帳 Excel（P108）：各類合計、每一筆的去向、專案進度比較、切換後檢查。"""

import io

from openpyxl import Workbook
from sqlalchemy.orm import Session

from app.models import LegacyImport
from app.services.ecn_effectivity import _sheet
from app.services.legacy import plan

TARGET = {"user": "帳號", "project": "專案", "task": "工作", "ecr": "ECR", "overtime": "加班", "task_file": "工作附件", "document": "文件"}


def reconcile_xlsx(db: Session, imp: LegacyImport) -> bytes:
    ctx = plan.Ctx(db, imp)
    wb = Workbook()
    counts = plan.reconcile(ctx)
    rows = [
        [c["label"], c["expected"], c["total"], c["import"], c["archive"], c["skip"], c["pending"], "相符" if c["ok"] else "不符"] for c in counts
    ]
    _sheet(
        wb, "對帳", ["類別", "舊系統筆數", "已歸類", "帶入", "封存", "不帶入", "待整理", "結果"], rows, [14, 12, 10, 10, 10, 10, 10, 10], first=True
    )
    names = {k: r.title for k, r in ctx.rows["user"].items()}
    every = []
    for kind, label in plan.KIND_LABEL.items():
        for r in ctx.rows[kind].values():
            every.append(
                [
                    label,
                    r.title,
                    r.status,
                    names.get(r.owner_id, ""),
                    r.day,
                    plan.ACTION_LABEL[r.action],
                    r.reason,
                    "；".join(r.notes or []),
                    f"{TARGET[r.target_type]} {r.target_id}" if r.target_type in TARGET and r.target_id else "",
                    r.error,
                    r.legacy_id,
                ]
            )
    _sheet(
        wb,
        "每一筆",
        ["類別", "名稱", "舊狀態", "負責人", "日期", "處理方式", "原因", "調整說明", "PDM 編號", "錯誤", "舊系統編號"],
        every,
        [12, 44, 12, 12, 12, 10, 26, 50, 14, 30, 24],
    )
    _sheet(
        wb,
        "專案進度",
        ["專案", "工作數", "已完成", "帶入的問題", "舊系統進度 %（權重）", "PDM 進度 %（工時）", "說明"],
        [
            [
                p["title"],
                p["tasks"],
                p["done"],
                p["issues"],
                p["old"] if p["old"] is not None else "未設定權重",
                p["new"],
                "併入現有專案，實際進度會加上原有的工作" if p["merge"] else "",
            ]
            for p in plan.progress(ctx)
        ],
        [36, 10, 10, 12, 22, 20, 40],
    )
    skipped = [[k, n, "不帶入；備份檔裡仍保留"] for k, n in ((imp.summary or {}).get("ignored") or {}).items()]
    if skipped:
        _sheet(wb, "不帶入的資料", ["資料", "筆數", "說明"], skipped, [24, 12, 30])
    return _bytes(wb)


def changes_xlsx(imp: LegacyImport) -> bytes:
    wb = Workbook()
    rows = [
        [
            c["at"],
            c["what"],
            c["label"],
            c["title"],
            c["status"],
            c["owner"],
            f"{TARGET[c['target_type']]} {c['target_id']}" if c.get("target_type") in TARGET and c.get("target_id") else "",
            c["legacy_id"],
        ]
        for c in (imp.summary or {}).get("changes", [])
    ]
    _sheet(
        wb,
        "切換後的變動",
        ["時間", "變動", "類別", "名稱", "狀態", "負責人", "PDM 編號", "舊系統編號"],
        rows,
        [18, 8, 12, 44, 12, 12, 14, 24],
        first=True,
    )
    return _bytes(wb)


def _bytes(wb: Workbook) -> bytes:
    for ws in wb:  # 舊資料的名稱若以 = 開頭，當成文字而不是公式
        for row in ws.iter_rows():
            for c in row:
                if c.data_type == "f":
                    c.data_type = "s"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
