"""数据库连接与会话管理模块。

使用 SQLAlchemy 2.0，针对 SQLite 自动开启 WAL 日志模式与外键约束，
防止后台单通道串行队列与前端并发读请求发生 `database is locked` 冲突。
"""

from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
  """所有 ORM 模型的统一基类。"""


def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
  """配置 SQLite 连接级 PRAGMA 参数。

  Args:
    dbapi_connection: 底层 sqlite3 连接对象。
    _connection_record: SQLAlchemy 连接池记录（未使用）。
  """
  cursor = dbapi_connection.cursor()
  cursor.execute("PRAGMA journal_mode=WAL;")
  cursor.execute("PRAGMA synchronous=NORMAL;")
  cursor.execute("PRAGMA foreign_keys=ON;")
  cursor.execute("PRAGMA busy_timeout=15000;")
  cursor.close()


connect_args = (
    {"check_same_thread": False}
    if settings.database_url.startswith("sqlite")
    else {}
)

engine: Engine = create_engine(
    settings.database_url,
    connect_args=connect_args,
    future=True,
    pool_pre_ping=True,
)

if settings.database_url.startswith("sqlite"):
  event.listen(engine, "connect", _configure_sqlite_connection)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
    class_=Session,
)


def init_db() -> None:
  """初始化数据库表结构，并兼容存量 SQLite 数据库的增量列迁移。"""
  # 延迟导入模型以确保所有表均注册至 Base.metadata
  from app import models  # noqa: F401
  from sqlalchemy import text

  Base.metadata.create_all(bind=engine)
  # 安全增量迁移：为存量 shots 表补齐 chain_from_prev 列（幂等）
  if settings.database_url.startswith("sqlite"):
    with engine.begin() as conn:
      cols = {
          row[1]
          for row in conn.execute(text("PRAGMA table_info(shots)")).fetchall()
      }
      if "chain_from_prev" not in cols:
        conn.execute(
            text(
                "ALTER TABLE shots ADD COLUMN chain_from_prev BOOLEAN NOT NULL DEFAULT 0"
            )
        )
      proj_cols = {
          row[1]
          for row in conn.execute(text("PRAGMA table_info(projects)")).fetchall()
      }
      if "continuity_ledger_json" not in proj_cols:
        conn.execute(
            text(
                "ALTER TABLE projects ADD COLUMN continuity_ledger_json TEXT NOT NULL DEFAULT '{}'"
            )
        )


def get_db() -> Generator[Session, None, None]:
  """FastAPI 依赖注入函数：提供按请求隔离的数据库会话。

  Yields:
    SQLAlchemy Session 实例。
  """
  db = SessionLocal()
  try:
    yield db
  finally:
    db.close()
