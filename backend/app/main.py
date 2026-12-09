import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from app.api import auth, documents, parts, projects, users, vendors
from app.config import get_settings
from app.db import SessionLocal
from app.models import Role, User
from app.security import hash_password
from app.services.versioning import VersioningError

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


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="PDM 工程資料管理系統", version="0.1.0", lifespan=lifespan)


@app.exception_handler(VersioningError)
async def versioning_error_handler(request: Request, exc: VersioningError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.get("/api/health")
def health():
    return {"status": "ok"}


app.include_router(auth.router)
app.include_router(users.router)
app.include_router(projects.router)
app.include_router(documents.router)
app.include_router(vendors.router)
app.include_router(parts.router)
