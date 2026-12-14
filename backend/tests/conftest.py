"""在收集测试模块、创建应用和数据库引擎之前隔离测试运行环境。"""

from pathlib import Path
from tempfile import TemporaryDirectory
import sys

import pytest


def pytest_configure(config: pytest.Config) -> None:
  """为当前 pytest 进程分配临时数据目录，结束时释放 SQLite 连接并清理。"""
  data = TemporaryDirectory(prefix="drama-tests-")
  root = Path(data.name)
  env = pytest.MonkeyPatch()
  # 所有目录显式覆盖，避免本机 .env 或现有环境变量指向生产素材。
  directories = {"DATA": root, "ASSET": root / "assets", "OUTPUT": root / "outputs", "TEMP": root / "temp"}
  for name, path in directories.items():
    env.setenv(f"DRAMA_{name}_DIR", str(path))
  env.setenv("DRAMA_DATABASE_URL", f"sqlite:///{(root / 'tests.db').as_posix()}")
  env.setenv("DRAMA_COMFYUI_BASE_URL", "http://127.0.0.1:8188")
  env.setenv("DRAMA_ALLOWED_SERVICE_HOSTS", '["localhost", "127.0.0.1"]')
  env.setenv("DRAMA_STRICT_LICENSE_GUARD", "false")
  env.setenv("DRAMA_REMOTE_ONLY_MODE", "false")
  env.syspath_prepend(str(Path(__file__).resolve().parents[1]))

  def cleanup() -> None:
    """Windows 要求先释放 SQLite 的文件句柄，再清理临时目录。"""
    database = sys.modules.get("app.database")
    if database is not None:
      database.engine.dispose()
    env.undo()
    data.cleanup()

  config.add_cleanup(cleanup)


@pytest.fixture(autouse=True)
def isolated_rows():
  """每个用例从空表开始，只操作本次 pytest 进程的临时数据库。"""
  from app import database
  from app.config import settings

  # 清理前核对连接的实际位置，避免误用已经加载的开发数据库引擎。
  db_path = Path(database.engine.url.database).resolve()
  if db_path != settings.data_dir.resolve() / "tests.db" or not db_path.parent.name.startswith("drama-tests-"):
    pytest.fail("数据库未隔离，停止测试")
  database.init_db()
  yield
  database.Base.metadata.drop_all(database.engine)


@pytest.fixture
def queue_without_renderer(monkeypatch):
  """API 入队测试使用真实数据库，暂停消费以免向开发机的渲染服务派单。"""
  from app.queue.gpu_queue import gpu_queue

  async def idle_start() -> None:
    """应用仍执行数据库初始化，渲染调度由其专门测试覆盖。"""

  monkeypatch.setattr(gpu_queue, "start", idle_start)
