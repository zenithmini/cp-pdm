"""背景工作（Celery）。啟動 worker：celery -A app.tasks worker -l info"""

from celery import Celery

from app.config import get_settings
from app.services.previews import generate_thumbnail

settings = get_settings()
celery_app = Celery("pdm", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.task_acks_late = True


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
