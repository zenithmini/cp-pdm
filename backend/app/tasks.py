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
