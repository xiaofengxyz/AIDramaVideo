"""AI 短剧/漫剧本地商业化生产系统 FastAPI 主入口。"""

from contextlib import asynccontextmanager
import logging
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.api import actors, nodes, openai_compat, projects, tasks, toonflow
from app.config import settings
from app.database import init_db
from app.queue.cluster_pool import cluster_pool
from app.queue.gpu_queue import gpu_queue
from app.security import ALLOWED_IMAGE_EXTENSIONS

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
app.include_router(openai_compat.router)

PREVIEW_EXTENSIONS = ALLOWED_IMAGE_EXTENSIONS | {".mp4", ".webm", ".mov", ".wav", ".mp3", ".flac"}


@app.api_route("/media/{media_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def media_preview(media_path: str) -> FileResponse:
  """按相对于数据目录的媒体路径返回预览文件，保留播放器的 Range 请求支持。"""
  # Windows 的驱动器、备用数据流和反斜线都不是预览 URL 的组成部分。
  parts = media_path.split("/")
  if any(part in {"", ".", ".."} or ":" in part or "\\" in part or "\x00" in part for part in parts):
    raise HTTPException(404)
  requested = settings.data_dir.joinpath(*parts)
  if requested.suffix.lower() not in PREVIEW_EXTENSIONS:
    raise HTTPException(404)
  try:
    target = requested.resolve(strict=True)
    # 同时检查请求路径和实际目标，防止链接跨出其所属媒体目录。
    for directory in (settings.asset_dir, settings.output_dir):
      if requested.is_relative_to(directory) and target.is_relative_to(directory.resolve()):
        if target.suffix.lower() in PREVIEW_EXTENSIONS and target.is_file():
          return FileResponse(target, headers={"X-Content-Type-Options": "nosniff"})
  except (OSError, RuntimeError, ValueError):
    # 缺失文件、无效路径或链接循环统一按不存在处理。
    pass
  raise HTTPException(404)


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
