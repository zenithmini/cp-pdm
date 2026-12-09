"""Alembic 環境：使用 app 的資料庫連線與資料模型。

新增或修改資料表後產生 migration：
    alembic revision --autogenerate -m "說明"
套用（後端啟動時也會自動執行）：
    alembic upgrade head
"""

from alembic import context

from app import models  # noqa: F401 — 載入所有資料模型
from app.db import Base, engine

target_metadata = Base.metadata


def run_migrations() -> None:
    connectable = context.config.attributes.get("connection") or engine
    if hasattr(connectable, "connect"):
        with connectable.connect() as connection:
            _run(connection)
            connection.commit()
    else:
        _run(connectable)


def _run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=connection.dialect.name == "sqlite",  # SQLite 修改欄位需要 batch 模式
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


run_migrations()
