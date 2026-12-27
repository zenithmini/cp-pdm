import gc
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from app.api import ai_chat, archive, legacy, lubrication, clamping, preload, index_comp, precision, access_review, cam_cases, training, inquiries, i18n, knowledge, assembly, control_plans, machine_params, quality, gauges, spc, ship_docs, service, shop, ai, maintenance, rollout, calc_packs, feedback, go_live, help, imports, approval_stamp, qr, field_reports, periodic_review, portal, submittals, paper_copies, lessons, materials, calcs, design_reviews, inspections, tolerance_stacks, self_checks, fmea, reuse, requirements, timesheets, ecn_effectivity, machines, part_eol, spares, sales_orders, sales_requests, line, model_options, part_search, drawing_std, prototypes, costing, dfm, mech_calc, fits, gates, std_parts, audit, auth, bom, cad, changes, delegations, deliverables, documents, erp, groups, impact, titleblock, items, markups, notifications, numbering, parts, projects, reports, reviews, schedule, system, transmittals, users, vendors, visual_compare, watermark, work_calendar, work_tasks, workflows
from app.config import get_settings, production_problems
from app.db import SessionLocal, engine
from app.models import Group, Role, StepMode, User, WorkflowStep, WorkflowStepGroup, WorkflowTemplate
from app.security import hash_password
from app.services import perf
from app.services.ai import index as _ai_index  # noqa: F401  註冊索引的 session 事件
from app.services.versioning import VersioningError
from app.version import VERSION

log = logging.getLogger("pdm")


ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def migrate() -> None:
    """套用 Alembic migration，把資料表更新到最新版本。"""
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(str(ALEMBIC_INI)), "head")


def init_db() -> None:
    """更新資料表，並在沒有任何使用者時建立初始管理員。"""
    migrate()
    s = get_settings()
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(User)) == 0:
            db.add(
                User(
                    username=s.admin_username,
                    display_name="系統管理員",
                    password_hash=hash_password(s.admin_password),
                    role=Role.admin,
                )
            )
            db.commit()
            log.warning("已建立初始管理員帳號 %s，請登入後立即修改密碼", s.admin_username)
        if db.scalar(select(func.count()).select_from(WorkflowTemplate)) == 0:
            # 預設流程：一關、群組「審核人員」（成員是初始管理員）、任一人核准；裝好就能送審
            group = db.scalar(select(Group).where(Group.name == "審核人員"))
            if not group:
                admin = db.scalar(select(User).where(User.role == Role.admin).order_by(User.id))
                group = Group(name="審核人員", description="預設流程的審核群組", members=[admin] if admin else [])
                db.add(group)
            db.add(
                WorkflowTemplate(
                    name="預設流程",
                    description="沒有指定流程的專案使用這個範本",
                    is_default=True,
                    steps=[WorkflowStep(order=0, name="審核", groups=[WorkflowStepGroup(group=group, mode=StepMode.any)])],
                )
            )
            db.commit()
        from app.services import knowledge_synonyms

        knowledge_synonyms.seed_defaults(db)  # P86：滾齒凸輪機構常用同義詞（只建一次）
        knowledge_synonyms.seed_more(db)  # P107


def check_production() -> None:
    problems = production_problems(get_settings())
    if problems:
        for p in problems:
            log.error("正式環境設定錯誤：%s", p)
        raise RuntimeError("正式環境設定不安全，系統拒絕啟動：" + "；".join(problems))


_gc_frozen = False


def freeze_startup_objects() -> None:
    """P73：把啟動時建立的物件（路由、模型、設定，約 60 萬個）移出垃圾回收的掃描範圍。
    不做的話，每次完整回收都要掃過它們，請求偶爾會多卡 0.4 秒。每個行程只做一次。"""
    global _gc_frozen
    if _gc_frozen:
        return
    _gc_frozen = True
    gc.collect()
    gc.freeze()


@asynccontextmanager
async def lifespan(app: FastAPI):
    check_production()
    init_db()
    freeze_startup_objects()
    yield


app = FastAPI(title="PDM 工程資料管理系統", version=VERSION, lifespan=lifespan)
perf.install(engine)
app.add_middleware(perf.TimingMiddleware)  # P73：Server-Timing 標頭與慢請求紀錄


@app.exception_handler(VersioningError)
async def versioning_error_handler(request: Request, exc: VersioningError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.get("/api/health")
def health():
    return {"status": "ok", "version": VERSION}


app.include_router(auth.router)
app.include_router(users.router)
app.include_router(projects.router)
app.include_router(documents.router)
app.include_router(vendors.router)
app.include_router(parts.router)
app.include_router(groups.router)
app.include_router(workflows.router)
app.include_router(reviews.router)
app.include_router(delegations.router)
app.include_router(changes.router)
app.include_router(notifications.router)
app.include_router(audit.router)
app.include_router(bom.router)
app.include_router(erp.router)
app.include_router(ai.router)
app.include_router(cad.router)
app.include_router(system.router)
app.include_router(watermark.router)
app.include_router(reports.router)
app.include_router(visual_compare.router)
app.include_router(deliverables.router)
app.include_router(transmittals.router)
app.include_router(schedule.router)
app.include_router(work_tasks.router)
app.include_router(work_calendar.router)
app.include_router(items.router)
app.include_router(markups.router)
app.include_router(numbering.router)
app.include_router(impact.router)
app.include_router(titleblock.router)
app.include_router(approval_stamp.router)
app.include_router(qr.router)
app.include_router(field_reports.router)
app.include_router(portal.router)
app.include_router(submittals.router)
app.include_router(paper_copies.router)
app.include_router(lessons.router)
app.include_router(materials.router)
app.include_router(calcs.router)
app.include_router(design_reviews.router)
app.include_router(inspections.router)
app.include_router(tolerance_stacks.router)
app.include_router(precision.router)
app.include_router(index_comp.router)
app.include_router(preload.router)
app.include_router(clamping.router)
app.include_router(lubrication.router)
app.include_router(self_checks.router)
app.include_router(fmea.router)
app.include_router(reuse.router)
app.include_router(requirements.router)
app.include_router(timesheets.router)
app.include_router(ecn_effectivity.router)
app.include_router(machines.router)
app.include_router(part_eol.router)
app.include_router(spares.router)
app.include_router(model_options.router)
app.include_router(part_search.router)
app.include_router(drawing_std.router)
app.include_router(prototypes.router)
app.include_router(costing.router)
app.include_router(dfm.router)
app.include_router(mech_calc.router)
app.include_router(calc_packs.router)
app.include_router(go_live.router)
app.include_router(imports.router)
app.include_router(legacy.router)
app.include_router(archive.router)
app.include_router(feedback.router)
app.include_router(help.router)
app.include_router(access_review.router)
app.include_router(ai_chat.router)
app.include_router(maintenance.router)
app.include_router(rollout.router)
app.include_router(fits.router)
app.include_router(gates.router)
app.include_router(std_parts.router)
app.include_router(periodic_review.router)
app.include_router(shop.router)
app.include_router(assembly.router)
app.include_router(ship_docs.router)
app.include_router(service.router)
app.include_router(quality.router)
app.include_router(gauges.router)
app.include_router(spc.router)
app.include_router(control_plans.router)
app.include_router(machine_params.router)
app.include_router(i18n.router)
app.include_router(knowledge.router)
app.include_router(cam_cases.router)
app.include_router(training.router)
app.include_router(inquiries.router)
app.include_router(sales_requests.router)
app.include_router(sales_orders.router)
app.include_router(line.router)
