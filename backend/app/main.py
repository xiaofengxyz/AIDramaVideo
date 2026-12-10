"""AI 短剧/漫剧本地商业化生产系统 FastAPI 主入口。"""

from contextlib import asynccontextmanager
import logging
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import actors, nodes, projects, tasks, toonflow
from app.config import settings
from app.database import init_db
from app.queue.cluster_pool import cluster_pool
from app.queue.gpu_queue import gpu_queue

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
  """管理数据库初始化与单卡串行 FIFO 队列生命周期。"""
  settings.ensure_directories()
  init_db()
  cluster_pool.ensure_local_node()
  await gpu_queue.start()
  try:
    yield
  finally:
    await gpu_queue.stop()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "面向 RTX 4060 8GB 本地消费级硬件的全链路商业化 AI 短剧/漫剧生产系统："
        "全局跨剧演员库 + Blender/ComfyUI 混合渲染路由 + 480P->1080P 超分补帧 + 商业后期合规封装。"
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册核心业务路由
app.include_router(actors.router)
app.include_router(projects.router)
app.include_router(tasks.router)
app.include_router(toonflow.router)
app.include_router(nodes.router)

# 挂载本地静态产物与资产预览目录（仅限沙箱 data_dir 内部）
app.mount(
    "/media",
    StaticFiles(directory=str(settings.data_dir.resolve())),
    name="media",
)


@app.get("/api/health", tags=["System"])
def health_check() -> dict:
  """系统健康检查与硬件合规配置摘要。"""
  return {
      "status": "ok",
      "app": settings.app_name,
      "version": settings.app_version,
      "target_spec": f"{settings.target_width}x{settings.target_height}@{settings.target_fps}fps",
      "queue_mode": "SINGLE_WORKER_FIFO_8GB_VRAM_GUARD",
  }
