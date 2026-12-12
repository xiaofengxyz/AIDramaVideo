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
  # 安全增量迁移：兼容存量 SQLite 数据库的新增列与唯一约束升级（幂等）
  if settings.database_url.startswith("sqlite"):
    with engine.begin() as conn:
      shot_cols = {
          row[1]
          for row in conn.execute(text("PRAGMA table_info(shots)")).fetchall()
      }
      if "chain_from_prev" not in shot_cols:
        conn.execute(
            text(
                "ALTER TABLE shots ADD COLUMN chain_from_prev BOOLEAN NOT NULL DEFAULT 0"
            )
        )
      if "secondary_cast_ids_json" not in shot_cols:
        conn.execute(
            text(
                "ALTER TABLE shots ADD COLUMN secondary_cast_ids_json TEXT NOT NULL DEFAULT '[]'"
            )
        )
      if "vfx_preset" not in shot_cols:
        conn.execute(
            text(
                "ALTER TABLE shots ADD COLUMN vfx_preset VARCHAR(32) NOT NULL DEFAULT 'NONE'"
            )
        )
      if "vfx_impact_time_sec" not in shot_cols:
        conn.execute(
            text(
                "ALTER TABLE shots ADD COLUMN vfx_impact_time_sec FLOAT NOT NULL DEFAULT 0.0"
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

      # 升级 project_actor_casts：若仍为旧表结构（无 age_stage 列或仍保留旧 uq_project_role_name），安全重建并保留全部存量数据
      cast_cols = {
          row[1]
          for row in conn.execute(
              text("PRAGMA table_info(project_actor_casts)")
          ).fetchall()
      }
      cast_sql_row = conn.execute(
          text(
              "SELECT sql FROM sqlite_master WHERE type='table' AND name='project_actor_casts'"
          )
      ).fetchone()
      cast_ddl = (cast_sql_row[0] if cast_sql_row else "") or ""
      needs_cast_rebuild = (
          "age_stage" not in cast_cols
          or "uq_project_role_name" in cast_ddl
      )
      if needs_cast_rebuild:
        conn.execute(text("PRAGMA foreign_keys=OFF;"))
        conn.execute(
            text(
                """
                CREATE TABLE project_actor_casts_new (
                    id VARCHAR(36) NOT NULL PRIMARY KEY,
                    project_id VARCHAR(36) NOT NULL,
                    character_id VARCHAR(36),
                    actor_id VARCHAR(36) NOT NULL,
                    role_name VARCHAR(100) NOT NULL,
                    age_stage VARCHAR(32) NOT NULL DEFAULT '默认',
                    outfit_name VARCHAR(64) NOT NULL DEFAULT '常服',
                    voice_override_id VARCHAR(128) NOT NULL DEFAULT '',
                    is_default_variant BOOLEAN NOT NULL DEFAULT 1,
                    role_description TEXT NOT NULL DEFAULT '',
                    outfit_override_prompt TEXT NOT NULL DEFAULT '',
                    outfit_ref_image_path VARCHAR(512) NOT NULL DEFAULT '',
                    hair_ref_image_path VARCHAR(512) NOT NULL DEFAULT '',
                    material_override_json TEXT NOT NULL DEFAULT '{}',
                    is_lead BOOLEAN NOT NULL DEFAULT 0,
                    created_at DATETIME,
                    CONSTRAINT uq_project_role_stage_outfit UNIQUE (project_id, role_name, age_stage, outfit_name),
                    FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
                    FOREIGN KEY(character_id) REFERENCES project_characters (id) ON DELETE CASCADE,
                    FOREIGN KEY(actor_id) REFERENCES actor_assets (id) ON DELETE RESTRICT
                )
                """
            )
        )
        sel_char = "character_id" if "character_id" in cast_cols else "NULL"
        sel_age = "age_stage" if "age_stage" in cast_cols else "'默认'"
        sel_outfit = "outfit_name" if "outfit_name" in cast_cols else "'常服'"
        sel_voice = "voice_override_id" if "voice_override_id" in cast_cols else "''"
        sel_def = "is_default_variant" if "is_default_variant" in cast_cols else "1"
        conn.execute(
            text(
                f"""
                INSERT INTO project_actor_casts_new (
                    id, project_id, character_id, actor_id, role_name,
                    age_stage, outfit_name, voice_override_id, is_default_variant,
                    role_description, outfit_override_prompt, outfit_ref_image_path,
                    hair_ref_image_path, material_override_json, is_lead, created_at
                )
                SELECT
                    id, project_id, {sel_char}, actor_id, role_name,
                    {sel_age}, {sel_outfit}, {sel_voice}, {sel_def},
                    role_description, outfit_override_prompt, outfit_ref_image_path,
                    hair_ref_image_path, material_override_json, is_lead, created_at
                FROM project_actor_casts
                """
            )
        )
        conn.execute(text("DROP TABLE project_actor_casts"))
        conn.execute(
            text(
                "ALTER TABLE project_actor_casts_new RENAME TO project_actor_casts"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_project_actor_casts_character_id "
                "ON project_actor_casts (character_id)"
            )
        )
        conn.execute(text("PRAGMA foreign_keys=ON;"))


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
