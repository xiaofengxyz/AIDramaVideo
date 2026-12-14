"""单卡 8GB 显存串行任务队列 API 与 SSE 实时进度推送端点。"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import RenderTask
from app.queue.event_bus import event_bus
from app.queue.gpu_queue import gpu_queue
from app.renderers.comfyui_client import ComfyUIClient
from app.schemas import RenderTaskOut

router = APIRouter(prefix="/api/tasks", tags=["GPU FIFO Task Queue"])


@router.get("", response_model=List[RenderTaskOut], summary="查询串行队列任务列表")
def list_tasks(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> List[RenderTask]:
  """按创建时间倒序查询任务队列记录。"""
  stmt = select(RenderTask).order_by(RenderTask.created_at.desc()).limit(limit)
  if status_filter:
    stmt = stmt.where(RenderTask.status == status_filter.upper())
  return list(db.execute(stmt).scalars().all())


@router.get("/stream", summary="订阅任务队列 SSE 实时进度流")
async def stream_task_events() -> StreamingResponse:
  """前端通过 EventSource 订阅单卡队列与显存守护实时事件。"""
  return StreamingResponse(
      event_bus.subscribe(),
      media_type="text/event-stream",
      headers={
          "Cache-Control": "no-cache",
          "Connection": "keep-alive",
          "X-Accel-Buffering": "no",
      },
  )


@router.post("/{task_id}/cancel", response_model=RenderTaskOut, summary="取消排队中的任务")
def cancel_task(task_id: str, db: Session = Depends(get_db)) -> RenderTask:
  """取消尚未开始执行的 QUEUED 任务。"""
  task = db.get(RenderTask, task_id)
  if not task:
    raise HTTPException(status_code=404, detail="任务不存在")
  if task.status != "QUEUED":
    raise HTTPException(
        status_code=400, detail=f"仅支持取消 QUEUED 状态任务，当前为 {task.status}"
    )
  task.status = "CANCELLED"
  db.commit()
  db.refresh(task)
  return task


@router.post("/{task_id}/retry", response_model=RenderTaskOut, summary="重试失败任务")
def retry_task(task_id: str, db: Session = Depends(get_db)) -> RenderTask:
  """将 FAILED 或 CANCELLED 任务重新放回串行队列。"""
  task = db.get(RenderTask, task_id)
  if not task:
    raise HTTPException(status_code=404, detail="任务不存在")
  if task.status not in ("FAILED", "CANCELLED"):
    raise HTTPException(status_code=400, detail="仅失败或已取消的任务支持重试")
  task.status = "QUEUED"
  task.progress = 0
  task.error_message = ""
  task.retry_count += 1
  db.commit()
  db.refresh(task)
  gpu_queue.notify()
  return task


@router.post("/vram/free", summary="手动触发 ComfyUI 显存清理")
async def manual_free_vram() -> dict:
  """向当前启用的所有 ComfyUI 节点发送 `/free` 卸载显存模型缓存。"""
  from app.queue.cluster_pool import cluster_pool

  results = await cluster_pool.free_all_vram()
  return {
      "freed": any(bool(item.get("freed")) for item in results),
      "nodes": results,
  }


@router.get("/comfyui/health", summary="检查 ComfyUI 算力集群在线状态与显存水位")
async def check_comfyui_health() -> dict:
  """探测远程/本地 ComfyUI 服务健康度及实时剩余显存（纯远程模式下不探测本机 8188）。"""
  from app.config import settings
  from app.queue.cluster_pool import cluster_pool

  if settings.remote_only_mode:
    nodes = await cluster_pool.refresh_all_health()
    online_nodes = [n for n in nodes if n.get("online")]
    primary = online_nodes[0] if online_nodes else (nodes[0] if nodes else None)
    return {
        "online": bool(online_nodes),
        "remote_only_mode": True,
        "base_url": primary.get("base_url", "") if primary else "",
        "gpu_name": primary.get("gpu_name", "") if primary else "",
        "vram_free_mb": primary.get("vram_free_mb", 0.0) if primary else 0.0,
        "online_count": len(online_nodes),
        "total_count": len(nodes),
        "nodes": nodes,
    }
  client = ComfyUIClient()
  return await client.check_health()
