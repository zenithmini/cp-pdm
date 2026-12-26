"""首頁儀表板與管理報表（P14）：所有登入者可看。"""

from datetime import date

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.common import disposition
from app.deps import DB, CurrentUser
from app.api.notifications import _unread
from app.models import Project, Role, User
from app.services import audit, permissions, reports

router = APIRouter(tags=["reports"])


@router.get("/api/dashboard/me")
def dashboard_me(db: DB, user: CurrentUser):
    data = permissions.filter_dashboard(user, reports.my_dashboard(db, user))
    data["counts"]["unread"] = _unread(db, user)
    data["users_need_job"] = 0
    if user.role == Role.admin:
        rows = db.scalars(select(User).where(User.is_active.is_(True)).options(selectinload(User.groups))).all()
        data["users_need_job"] = sum(1 for u in rows if permissions.needs_job(u))
    return data


def _params(start: date | None, end: date | None) -> tuple[date, date]:
    d_start, d_end = reports.default_range()
    start, end = start or d_start, end or d_end
    if start > end:
        raise HTTPException(422, "開始日期不能晚於結束日期")
    if (end - start).days > 366 * 5:
        raise HTTPException(422, "期間最長 5 年")
    return start, end


LIST_CAP = 100  # P73：畫面清單最多 100 筆，完整內容請匯出 Excel


@router.get("/api/reports/summary")
def summary(
    db: DB,
    _: CurrentUser,
    start: date | None = None,
    end: date | None = None,
    project_id: int | None = Query(None, description="0 = 未指定專案"),
    stuck_days: float = Query(3, ge=0, le=365),
):
    start, end = _params(start, end)
    return reports.summary(db, start, end, project_id, stuck_days, list_cap=LIST_CAP)


@router.get("/api/reports/export.xlsx")
def export(
    db: DB,
    user: CurrentUser,
    start: date | None = None,
    end: date | None = None,
    project_id: int | None = None,
    stuck_days: float = Query(3, ge=0, le=365),
):
    start, end = _params(start, end)
    data = reports.summary(db, start, end, project_id, stuck_days, with_rows=True)
    if project_id is None:
        label = "全部專案"
    elif project_id == 0:
        label = "未指定專案"
    else:
        p = db.get(Project, project_id)
        label = f"{p.code} {p.name}" if p else f"專案 #{project_id}"
    content = reports.export_excel(data, label)
    audit.log(db, user, "report_export", "system", None, start=str(start), end=str(end), project=label)
    db.commit()
    return Response(
        content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": disposition(f"PDM報表_{start}_{end}.xlsx")},
    )
