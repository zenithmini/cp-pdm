"""背景工作（Celery）。啟動 worker：celery -A app.tasks worker -l info"""

from celery import Celery
from celery.schedules import crontab

from app.config import get_settings
from app.services.previews import generate_thumbnail

settings = get_settings()
celery_app = Celery("pdm", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.task_acks_late = True
celery_app.conf.timezone = settings.timezone
# worker 以 -B 啟動時的排程：每天送交付提醒；啟用 AD 時另外每天同步人員與群組
celery_app.conf.beat_schedule = {
    "deliverable-reminders": {"task": "pdm.deliverable_reminders", "schedule": crontab(hour=settings.deliverable_remind_hour, minute=7)},
    "erp-retry": {"task": "pdm.erp_retry", "schedule": crontab(minute="*/10")},
    # P106：到了設定的星期與時間就產生週報；主機當時沒開，開機後補最近一期
    "weekly-reports": {"task": "pdm.weekly_reports", "schedule": crontab(minute="*/10")},
    # P109：比對訂單的階段、出貨與延誤，有變化才通知
    "sales-orders": {"task": "pdm.sales_orders", "schedule": crontab(minute="*/10")},
    # P110：LINE 早上彙整、合併與送出；worker 忙不過來時丟掉過期的，不要堆積
    "line": {"task": "pdm.line", "schedule": crontab(), "options": {"expires": 55}},
    # P86：知識向量增量更新（向量搜尋未開啟時直接跳過）、搜尋紀錄保留 365 天
    "knowledge-embed": {"task": "pdm.knowledge_embed", "schedule": crontab(minute="3-59/15")},
    # P107：更新後補算搜尋文字（已是最新時直接跳過）
    "ai-search-text": {"task": "pdm.ai_search_text", "schedule": crontab(minute="*/10")},
    "knowledge-purge": {"task": "pdm.knowledge_purge", "schedule": crontab(hour=3, minute=17)},
}
if settings.ldap_enabled:
    celery_app.conf.beat_schedule["ldap-sync"] = {"task": "pdm.ldap_sync", "schedule": crontab(hour=settings.ldap_sync_hour, minute=7)}


@celery_app.task(name="pdm.deliverable_reminders")
def deliverable_reminders_task() -> dict:
    from app.db import SessionLocal
    from app.services import (
        deliverables,
        design_reviews,
        ecn_effectivity,
        feedback,
        fmea,
        gates,
        machines,
        maintenance,
        rollout,
        numbering,
        paper_copies,
        part_eol,
        periodic_review,
        prototypes,
        submittals,
        timesheets,
        transmittals,
    )

    with SessionLocal() as db:
        stats = deliverables.send_reminders(db)
        from app.services import overtime, work_tasks

        stats.update(work_tasks.send_reminders(db))  # P105：工作到期與逾期
        stats.update(overtime.send_reminders(db))  # P106：加班太久沒核准
        stats.update(transmittals.send_reminders(db))
        from app.services.line import sender

        sender.purge(db)  # P110：LINE 發送紀錄保留 90 天
        stats.update(numbering.send_reminders(db))
        stats.update(periodic_review.send_reminders(db))
        stats.update(submittals.send_reminders(db))
        stats.update(paper_copies.send_reminders(db))
        stats.update(design_reviews.send_reminders(db))
        stats.update(fmea.send_reminders(db))
        stats.update(timesheets.send_reminders(db))
        stats.update(ecn_effectivity.send_reminders(db))
        stats.update(machines.send_reminders(db))
        stats.update(part_eol.send_reminders(db))
        stats.update(prototypes.send_reminders(db))
        stats.update(gates.send_reminders(db))
        from app.services import training

        stats.update(training.send_reminders(db))  # P92：新人訓練到期與逾期
        from app.services import inquiries

        stats.update(inquiries.send_reminders(db))  # P93：詢價回覆期限
        from app.services import sales_requests

        stats.update(sales_requests.daily(db))  # P109：需求單太久沒確認就提醒，之後自動結案
        stats.update(feedback.send_reminders(db))
        stats.update(maintenance.run_auto(db))
        stats.update(maintenance.send_reminders(db))
        stats.update(rollout.daily(db))
        from app.services import service

        stats.update(service.send_reminders(db))  # P77：保固到期與工單逾期
        from app.services import quality

        stats.update(quality.send_reminders(db))  # P78：品質異常與行動項目逾期
        from app.services import gauges

        stats.update(gauges.send_reminders(db))  # P79：量具校正、治具點檢到期與借用逾期
        from app.services import lubrication

        stats.update(lubrication.send_reminders(db))  # P101：換油到期
        from app.services import spc

        stats.update(spc.daily(db))  # P80：SPC 判異與每週摘要
        from app.services import perf

        stats.update(perf.purge(db))  # P73：慢請求只保留 30 天
        from app.services.legacy import run as legacy_run

        stats["legacy_backups_deleted"] = legacy_run.tidy(db)  # P108：正式匯入 30 天後刪除舊系統備份檔
        db.commit()
        return stats


@celery_app.task(name="pdm.ldap_sync")
def ldap_sync_task() -> dict:
    from app.db import SessionLocal
    from app.services import ldap_auth

    with SessionLocal() as db:
        try:
            stats = ldap_auth.sync_all(db)
        except ldap_auth.LdapUnavailable as e:
            db.commit()  # 儲存失敗紀錄
            return {"ok": False, "error": str(e)}
        db.commit()
        return {"ok": True, **stats}


@celery_app.task(name="pdm.thumbnail")
def thumbnail_task(file_id: int, filename: str) -> str:
    return generate_thumbnail(file_id, filename)


def schedule_thumbnail(file_id: int, filename: str) -> None:
    """要在資料庫 commit 之後呼叫。"""
    if settings.task_mode == "inline":
        generate_thumbnail(file_id, filename)
    else:
        thumbnail_task.delay(file_id, filename)


@celery_app.task(name="pdm.email")
def email_task(to: str, subject: str, body: str, link: str) -> None:
    from app.services.notify import send_email

    send_email(to, subject, body, link)


def schedule_email(to: str, subject: str, body: str, link: str = "") -> None:
    """在資料庫 commit 之後呼叫（由 services.notify 自動處理）。"""
    if settings.task_mode == "inline":
        from app.services.notify import send_email

        send_email(to, subject, body, link)
    else:
        email_task.delay(to, subject, body, link)


@celery_app.task(name="pdm.webhook")
def webhook_task(payload: dict) -> bool:
    from app.services.erp import send_webhook

    return send_webhook(payload)


def schedule_webhook(payload: dict) -> None:
    """在資料庫 commit 之後呼叫（由 services.erp 自動處理）。"""
    if settings.task_mode == "inline":
        from app.services.erp import send_webhook

        send_webhook(payload)
    else:
        webhook_task.delay(payload)


@celery_app.task(name="pdm.erp_push")
def erp_push_task(ids: list[int]) -> None:
    from app.services.erp import deliver

    deliver(ids)


def schedule_erp_push(ids: list[int]) -> None:
    """料號事件在資料庫 commit 之後推送（由 services.erp 自動處理）。"""
    if settings.task_mode == "inline":
        from app.services.erp import deliver

        deliver(ids)
    else:
        erp_push_task.delay(ids)


@celery_app.task(name="pdm.erp_retry")
def erp_retry_task() -> int:
    from app.db import SessionLocal
    from app.services.erp import retry_due

    with SessionLocal() as db:
        n = retry_due(db)
        db.commit()
    return n


@celery_app.task(name="pdm.sales_orders")
def sales_orders_task() -> int:
    from app.db import SessionLocal
    from app.services import sales_orders

    with SessionLocal() as db:
        changed = sales_orders.sync(db)
        db.commit()
    return changed


@celery_app.task(name="pdm.line")
def line_task() -> dict:
    from app.db import SessionLocal
    from app.services.line import sender

    with SessionLocal() as db:
        return sender.tick(db)


@celery_app.task(name="pdm.weekly_reports")
def weekly_reports_task() -> dict:
    from app.db import SessionLocal
    from app.services import weekly_reports

    with SessionLocal() as db:
        stats = weekly_reports.run_due(db)
        db.commit()
    return stats


@celery_app.task(name="pdm.knowledge_embed")
def knowledge_embed_task() -> dict:
    from app.db import SessionLocal
    from app.services import knowledge_vectors

    with SessionLocal() as db:
        return knowledge_vectors.sync(db)


def schedule_knowledge_embed() -> dict:
    """管理員按「重建知識向量」：inline 模式直接執行並回傳結果，否則排入背景。"""
    if settings.task_mode == "inline":
        return knowledge_embed_task()
    knowledge_embed_task.delay()
    return {"queued": True}


@celery_app.task(name="pdm.knowledge_purge")
def knowledge_purge_task() -> int:
    from app.db import SessionLocal
    from app.services import knowledge_log

    with SessionLocal() as db:
        from app.services.ai import chat

        chat.expire_stale(db)
        chat.purge(db)
        return knowledge_log.purge(db)


@celery_app.task(name="pdm.ai_turn")
def ai_turn_task(turn_id: int) -> str:
    from app.services.ai.chat import run_turn

    return run_turn(turn_id)


def schedule_ai_turn(turn_id: int) -> None:
    """背景回答一則提問（P107）；重複送達時第二次會直接跳過。"""
    if settings.task_mode == "inline":
        ai_turn_task(turn_id)
    else:
        ai_turn_task.delay(turn_id)


@celery_app.task(name="pdm.ai_search_text")
def search_text_task() -> int:
    """更新後補算段落的搜尋文字（P107）；已是最新時直接跳過。"""
    from app.db import SessionLocal
    from app.services.ai import index

    with SessionLocal() as db:
        return index.refresh(db) if index.needs_refresh(db) else 0


@celery_app.task(name="pdm.ai_index")
def index_task(doc_id: int) -> str:
    from app.services.ai.index import run_reindex

    return run_reindex(doc_id)


def schedule_index(doc_id: int) -> None:
    """重建一份文件的全文索引（在資料庫 commit 之後呼叫，由 services.ai.index 自動處理）。"""
    if settings.task_mode == "inline":
        from app.services.ai.index import run_reindex

        run_reindex(doc_id)
    else:
        index_task.delay(doc_id)


@celery_app.task(name="pdm.ai_extract")
def extract_task(doc_id: int) -> int:
    from app.services.ai.extract import run_auto_extract

    return run_auto_extract(doc_id)


def schedule_extract(doc_id: int) -> None:
    """上傳後自動擷取（管理員開啟時）。"""
    if settings.task_mode == "inline":
        from app.services.ai.extract import run_auto_extract

        run_auto_extract(doc_id)
    else:
        extract_task.delay(doc_id)


@celery_app.task(name="pdm.titleblock")
def titleblock_task(version_id: int) -> str:
    from app.services.titleblock import run_check

    return run_check(version_id)


def schedule_titleblock(version_id: int) -> None:
    """圖面標題欄檢查（P23）：上傳、簽入後與管理員「檢查全部」。"""
    if settings.task_mode == "inline":
        from app.services.titleblock import run_check

        run_check(version_id)
    else:
        titleblock_task.delay(version_id)


@celery_app.task(name="pdm.annotation")
def annotation_task(version_id: int) -> str:
    from app.services.drawing_std import run_check

    return run_check(version_id)


def schedule_annotation(version_id: int) -> None:
    """圖面標註檢查（P50）：上傳、簽入後與管理員「重新檢查全部」。"""
    if settings.task_mode == "inline":
        from app.services.drawing_std import run_check

        run_check(version_id)
    else:
        annotation_task.delay(version_id)


@celery_app.task(name="pdm.geometry_backfill")
def geometry_backfill_task() -> int:
    from app.db import SessionLocal
    from app.services.part_search import compute_missing_stl

    with SessionLocal() as db:
        return compute_missing_stl(db)


def schedule_geometry_backfill() -> None:
    """P49：補算所有還沒有外形特徵的 STL。"""
    if settings.task_mode == "inline":
        geometry_backfill_task()
    else:
        geometry_backfill_task.delay()


@celery_app.task(name="pdm.import_analyze")
def import_analyze_task(batch_id: int) -> None:
    from app.db import SessionLocal
    from app.services import importer

    with SessionLocal() as db:
        importer.analyze(db, importer.get_batch(db, batch_id))


@celery_app.task(name="pdm.import_run")
def import_run_task(batch_id: int) -> None:
    from app.db import SessionLocal
    from app.services import importer

    with SessionLocal() as db:
        importer.run(db, batch_id)


def schedule_import(batch_id: int, analyze: bool = False) -> None:
    """P67 舊圖匯入精靈：分析（計算 SHA-256）與匯入都在背景執行；要在 commit 之後呼叫。"""
    task = import_analyze_task if analyze else import_run_task
    if settings.task_mode == "inline":
        task(batch_id)
    else:
        task.delay(batch_id)


@celery_app.task(name="pdm.legacy_read")
def legacy_read_task(imp_id: int) -> None:
    from app.services.legacy import run

    run.read(imp_id)


@celery_app.task(name="pdm.legacy_run")
def legacy_run_task(imp_id: int) -> None:
    from app.services.legacy import run

    run.run(imp_id)


def schedule_legacy(imp_id: int, read: bool = False) -> None:
    """P108 舊系統匯入：讀取備份與寫入都在背景執行；要在 commit 之後呼叫。"""
    task = legacy_read_task if read else legacy_run_task
    if settings.task_mode == "inline":
        task(imp_id)
    else:
        task.delay(imp_id)
