"""切換後檢查（P108）：再讀一次舊系統的備份，列出正式匯入之後還有誰在舊系統輸入了什麼。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import LegacyImport, LegacyRow
from app.services.legacy import plan
from app.services.legacy.reader import Backup, LegacyError

# 系統自動產生的不算；假日與請假併在設定與人員裡比對
SKIP_FIELDS = {"version", "updated_at", "created_at"}
KINDS = ("project", "task", "issue", "form", "overtime", "report", "file", "leave", "holiday", "pdf", "user")


def _same(a: dict, b: dict) -> bool:
    return {k: v for k, v in a.items() if k not in SKIP_FIELDS} == {k: v for k, v in b.items() if k not in SKIP_FIELDS}


def compare(db: Session, imp: LegacyImport, bk: Backup) -> None:
    from app.services.legacy.run import final

    base = final(db)
    if base is None:
        raise LegacyError(409, "還沒有正式匯入，不能做切換後檢查")
    old = {(r.kind, r.legacy_id): r for r in db.scalars(select(LegacyRow).where(LegacyRow.import_id == base.id))}
    names = {r.legacy_id: r.title for r in old.values() if r.kind == "user"}
    new = plan.rows_of(bk)
    names |= {r["legacy_id"]: r["title"] for r in new if r["kind"] == "user"}
    out, seen = [], set()
    for r in new:
        k = (r["kind"], r["legacy_id"])
        seen.add(k)
        if r["kind"] not in KINDS or r["kind"] == "report" and r["body"].get("automatic"):
            continue
        o = old.get(k)
        if o is None:
            what = "新增"
        elif r["status"] == "已刪除" and o.status != "已刪除":
            what = "刪除"
        elif r["kind"] in ("file", "leave", "holiday") or r["version"] == o.version:
            continue
        elif r["kind"] in ("user", "pdf") and _same(_plain(r["body"]), _plain(o.body)):
            continue
        else:
            what = "修改"
        out.append(
            {
                "kind": r["kind"],
                "label": plan.KIND_LABEL[r["kind"]],
                "what": what,
                "title": r["title"],
                "status": r["status"],
                "owner": names.get(r["owner_id"], ""),
                "at": plan.when(r["body"].get("updated_at") or r["body"].get("at")),
                "legacy_id": r["legacy_id"],
                "target_type": o.target_type if o else "",
                "target_id": o.target_id if o else None,
            }
        )
    for k, o in old.items():
        if k not in seen and o.kind in KINDS and o.status != "已刪除" and not (o.kind == "report" and o.body.get("automatic")):
            out.append(
                {
                    "kind": o.kind,
                    "label": plan.KIND_LABEL[o.kind],
                    "what": "刪除",
                    "title": o.title,
                    "status": o.status,
                    "owner": names.get(o.owner_id, ""),
                    "at": "",
                    "legacy_id": o.legacy_id,
                    "target_type": o.target_type,
                    "target_id": o.target_id,
                }
            )
    out.sort(key=lambda x: (x["at"] == "", x["at"]), reverse=False)
    imp.summary = {
        "backup_at": plan.when(bk.manifest.get("created_at")),
        "base": base.id,
        "base_backup_at": (base.summary or {}).get("backup_at", ""),
        "changes": out,
    }


def _plain(b: dict) -> dict:
    return {k: v for k, v in b.items() if k not in ("suggest", "missing", "bytes", "leave")}
