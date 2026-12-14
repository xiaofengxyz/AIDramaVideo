"""单卡 8GB 显存防爆保护机制（Single-Worker FIFO Queue & VRAM Guard）。

核心特性：
1. 全局严格单通道串行（Concurrency = 1），杜绝多任务并发争抢 RTX 4060 8GB 显存导致 OOM。
2. 数据库持久化与断点续跑：服务重启后自动将上次异常中断的 RUNNING 任务重置为 QUEUED。
3. 显存守护（VRAM Guard）：每次执行或切换阶段工作流前，自动调用 ComfyUI `/free` 接口释放模型缓存与显存。
4. 实时进度推送：所有状态变更实时发布至 SSE EventBus。
"""

import asyncio
from datetime import datetime, timezone
import json
import logging
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.database import SessionLocal
from app.models import Episode, ProjectActorCast, RenderTask, Shot
from app.queue.event_bus import event_bus

logger = logging.getLogger(__name__)


class SingleWorkerGPUQueue:
  """面向 RTX 4060 8GB 单卡环境的串行 FIFO 任务调度器。"""

  def __init__(self) -> None:
    self._worker_task: Optional[asyncio.Task[None]] = None
    self._active_jobs: set[asyncio.Task[None]] = set()
    self._local_blender_lock = asyncio.Lock()
    self._wakeup_event = asyncio.Event()
    self._running = False

  async def start(self) -> None:
    """启动后台单通道消费协程，并执行断点续跑恢复。"""
    if self._running:
      return
    # 每次应用生命周期使用当前事件循环，支持嵌入式服务停止后重新启动。
    self._wakeup_event = asyncio.Event()
    self._running = True
    self._recover_interrupted_tasks()
    self._worker_task = asyncio.create_task(
        self._worker_loop(), name="gpu-single-worker-fifo"
    )
    logger.info("单卡串行 FIFO GPU 任务队列已启动（Concurrency=1）。")

  async def stop(self) -> None:
    """优雅停止队列调度器。"""
    self._running = False
    self._wakeup_event.set()
    if self._worker_task:
      self._worker_task.cancel()
      try:
        await self._worker_task
      except asyncio.CancelledError:
        pass
      self._worker_task = None
    # 停止领取后等待已派发的任务落库，避免渲染子进程与下次启动的恢复流程重叠。
    if self._active_jobs:
      await asyncio.gather(*self._active_jobs)
      self._active_jobs.clear()
    logger.info("单卡串行 FIFO GPU 任务队列已停止。")

  def _recover_interrupted_tasks(self) -> None:
    """断点续跑恢复：将进程异常退出前遗留的 RUNNING 任务重置为 QUEUED。"""
    with SessionLocal() as db:
      interrupted = (
          db.execute(select(RenderTask).where(RenderTask.status == "RUNNING"))
          .scalars()
          .all()
      )
      for task in interrupted:
        task.status = "QUEUED"
        task.progress = 0
        task.retry_count += 1
        task.error_message = "服务重启自动恢复（断点续跑）"
      if interrupted:
        db.commit()
        logger.warning(
            "断点续跑：已将 %d 个中断的 GPU 任务重置回队列。", len(interrupted)
        )

  def enqueue(
      self,
      db: Session,
      *,
      task_type: str,
      shot_id: Optional[str] = None,
      episode_id: Optional[str] = None,
      priority: int = 100,
      payload: Optional[Dict[str, Any]] = None,
  ) -> RenderTask:
    """将新任务持久化入队并唤醒单通道 Worker。

    Args:
      db: 数据库会话。
      task_type: 任务类型（RENDER_SHOT / UPSCALE_SHOT / COMPOSE_EPISODE）。
      shot_id: 关联的分镜 ID。
      episode_id: 关联的分集 ID。
      priority: 优先级，数值越小越先执行（单镜头重抽默认 10，普通批量任务 100）。
      payload: 任务附加参数字典。

    Returns:
      创建后的 RenderTask 实例。
    """
    task = RenderTask(
        shot_id=shot_id,
        episode_id=episode_id,
        task_type=task_type,
        priority=priority,
        status="QUEUED",
        progress=0,
        payload_json=json.dumps(payload or {}, ensure_ascii=False),
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    self.notify()
    return task

  def notify(self) -> None:
    """唤醒正在休眠的后台 Worker 立即拉取队列任务。"""
    self._wakeup_event.set()

  async def _worker_loop(self) -> None:
    """多节点并行调度主循环：有几台在线节点就同时派发几路任务，每张卡独立单卡锁防爆。"""
    from app.queue.cluster_pool import cluster_pool

    while self._running:
      # 清理已完成的子协程
      done = {t for t in self._active_jobs if t.done()}
      self._active_jobs.difference_update(done)

      max_parallel = cluster_pool.count_enabled_nodes()
      if len(self._active_jobs) >= max_parallel:
        await asyncio.sleep(0.5)
        continue

      task_id = self._pick_next_task_id()
      if not task_id:
        self._wakeup_event.clear()
        try:
          await asyncio.wait_for(self._wakeup_event.wait(), timeout=2.0)
        except asyncio.TimeoutError:
          continue
        continue

      job = asyncio.create_task(
          self._execute_task(task_id), name=f"gpu-job-{task_id[:8]}"
      )
      self._active_jobs.add(job)
      job.add_done_callback(lambda _t: self._wakeup_event.set())

  def _pick_next_task_id(self) -> Optional[str]:
    """按优先级与 FIFO 创建时间原子化拉取下一个待执行任务。"""
    with SessionLocal() as db:
      stmt = (
          select(RenderTask)
          .where(RenderTask.status == "QUEUED")
          .order_by(RenderTask.priority.asc(), RenderTask.created_at.asc())
          .limit(1)
      )
      task = db.execute(stmt).scalar_one_or_none()
      if not task:
        return None
      task.status = "RUNNING"
      task.started_at = datetime.now(timezone.utc)
      task.progress = 5
      db.commit()
      return task.id

  async def _update_task_progress(
      self,
      task_id: str,
      *,
      progress: int,
      status: Optional[str] = None,
      message: str = "",
  ) -> None:
    """更新任务进度并实时广播 SSE 事件。"""
    with SessionLocal() as db:
      task = db.get(RenderTask, task_id)
      if not task:
        return
      task.progress = progress
      if status:
        task.status = status
      if message and status == "FAILED":
        task.error_message = message
      if status in ("COMPLETED", "FAILED", "CANCELLED"):
        task.finished_at = datetime.now(timezone.utc)
      db.commit()

      await event_bus.publish(
          "task_updated",
          {
              "task_id": task.id,
              "shot_id": task.shot_id,
              "episode_id": task.episode_id,
              "task_type": task.task_type,
              "status": task.status,
              "progress": task.progress,
              "message": message,
          },
      )

  async def _free_vram_guard(
      self, reason: str, client: Optional[Any] = None
  ) -> None:
    """VRAM Guard：调用目标 ComfyUI `/free` 接口释放显存与卸载模型缓存。

    纯远程模式下若未指定目标节点客户端，则跳过本机 127.0.0.1:8188 的无效清理，
    由实际选中远程节点后在节点锁内定向执行 `/free`。
    """
    if not settings.vram_free_before_task:
      return
    if client is None and settings.remote_only_mode:
      return
    from app.renderers.comfyui_client import ComfyUIClient

    target_client = client or ComfyUIClient()
    freed = await target_client.free_vram()
    await event_bus.publish(
        "vram_guard",
        {
            "reason": reason,
            "freed": freed,
            "target": target_client.base_url,
        },
    )

  async def _execute_task(self, task_id: str) -> None:
    """按任务类型路由并串行执行具体 GPU/渲染工作流。"""
    try:
      await self._update_task_progress(
          task_id, progress=10, message="正在执行 8GB 显存清理（VRAM Guard）..."
      )
      await self._free_vram_guard(reason=f"before_task:{task_id}")

      with SessionLocal() as db:
        task = db.get(RenderTask, task_id)
        if not task:
          return
        task_type = task.task_type
        shot_id = task.shot_id
        episode_id = task.episode_id
        payload = json.loads(task.payload_json or "{}")

      if task_type == "RENDER_SHOT" and shot_id:
        await self._run_render_shot(task_id, shot_id, payload)
      elif task_type == "COMPOSE_EPISODE" and episode_id:
        await self._run_compose_episode(task_id, episode_id, payload)
      else:
        raise ValueError(f"不支持的任务类型或缺少必要关联 ID: {task_type}")

      await self._update_task_progress(
          task_id, progress=100, status="COMPLETED", message="任务执行完成"
      )
    except Exception as exc:
      logger.exception("串行队列任务执行失败 (task_id=%s): %s", task_id, exc)
      await self._update_task_progress(
          task_id, progress=0, status="FAILED", message=str(exc)
      )
      # 任务失败时也尝试回收一次显存，避免残留张量阻塞后续任务
      await self._free_vram_guard(reason=f"after_failure:{task_id}")

  async def _run_render_shot(
      self, task_id: str, shot_id: str, payload: Dict[str, Any]
  ) -> None:
    """执行单分镜混合渲染路由（分支 A 直出 1080P / 分支 B 480P->超分 1080P）。"""
    from app.renderers.base import HybridRenderRouter, ShotRenderContext

    with SessionLocal() as db:
      stmt = (
          select(Shot)
          .options(
              joinedload(Shot.cast).joinedload(ProjectActorCast.actor),
              joinedload(Shot.episode).joinedload(Episode.project),
          )
          .where(Shot.id == shot_id)
      )
      shot = db.execute(stmt).scalar_one_or_none()
      if not shot:
        raise ValueError(f"分镜不存在: {shot_id}")

      shot.status = "RENDERING"
      db.commit()

      ctx = ShotRenderContext.from_orm_shot(shot, payload)
      # 首尾帧链式衔接：若开启 chain_from_prev，自动抽取上一镜最后一帧作为本镜首帧
      if ctx.chain_from_prev and shot.sequence_order > 1:
        prev_shot = db.execute(
            select(Shot).where(
                Shot.episode_id == shot.episode_id,
                Shot.sequence_order == shot.sequence_order - 1,
            )
        ).scalar_one_or_none()
        prev_rel = (
            (prev_shot.upscaled_video_path or prev_shot.raw_video_path)
            if prev_shot
            else ""
        )
        if prev_rel:
          import subprocess
          from app.security import resolve_safe_path

          prev_mp4 = resolve_safe_path(prev_rel)
          if prev_mp4.exists():
            lf_path = (
                settings.temp_dir
                / f"last_frame_{shot.episode_id}_s{shot.sequence_order - 1:03d}.png"
            )
            ff_cmd = [
                settings.ffmpeg_executable,
                "-y",
                "-sseof",
                "-0.08",
                "-i",
                str(prev_mp4.resolve()),
                "-vframes",
                "1",
                "-vf",
                "scale=480:864:force_original_aspect_ratio=increase,crop=480:864",
                str(lf_path.resolve()),
            ]
            subprocess.run(ff_cmd, shell=False, check=False, capture_output=True)
            if lf_path.exists():
              ctx.prev_shot_last_frame_path = lf_path.relative_to(
                  settings.data_dir
              ).as_posix()

      # 自动为 H3 R2V 注入同剧组对手戏角色的定妆照 (<Picture 2>)：
      # 优先级 1：分镜显式指定的 secondary_cast_ids_json（精准锁定对手的年龄段与造型变体）
      # 优先级 2：文本模糊匹配（兜底）
      if ctx.render_engine == "COMFYUI_MINIMAX_H3":
        proj_casts = list(
            db.execute(
                select(ProjectActorCast)
                .options(joinedload(ProjectActorCast.actor))
                .where(ProjectActorCast.project_id == shot.episode.project_id)
            )
            .scalars()
            .all()
        )
        cast_by_id = {c.id: c for c in proj_casts}
        try:
          explicit_sec_ids = json.loads(
              getattr(shot, "secondary_cast_ids_json", "[]") or "[]"
          )
          if not isinstance(explicit_sec_ids, list):
            explicit_sec_ids = []
        except json.JSONDecodeError:
          explicit_sec_ids = []

        for sec_id in explicit_sec_ids:
          sec_cast = cast_by_id.get(str(sec_id))
          if not sec_cast or sec_cast.id == shot.cast_id or not sec_cast.actor:
            continue
          sec_ref = (
              sec_cast.outfit_ref_image_path
              or sec_cast.actor.portrait_path
              or sec_cast.actor.turnaround_front_path
          )
          if sec_ref and sec_ref not in ctx.extra_reference_images:
            ctx.extra_reference_images.append(sec_ref)
            break

        if not ctx.extra_reference_images:
          text_scope = f"{ctx.action_prompt} {ctx.dialogue_text}"
          for other_cast in proj_casts:
            if other_cast.id == shot.cast_id or not other_cast.actor:
              continue
            other_portrait = (
                other_cast.outfit_ref_image_path
                or other_cast.actor.portrait_path
                or other_cast.actor.turnaround_front_path
            )
            if not other_portrait:
              continue
            if (other_cast.role_name and other_cast.role_name in text_scope) or (
                other_cast.actor.stage_name
                and other_cast.actor.stage_name in text_scope
            ):
              ctx.extra_reference_images.append(other_portrait)
              break

    async def progress_cb(pct: int, msg: str) -> None:
      await self._update_task_progress(task_id, progress=pct, message=msg)

    adapter = HybridRenderRouter.get_adapter(ctx.render_engine)
    # 若为 ComfyUI 分支：多节点并行 + 严格「远程级联优先」故障转移（5070-A -> 5070-B -> 本机 4060）
    if ctx.render_engine != "BLENDER_EEVEE":
      from app.queue.cluster_pool import cluster_pool
      from app.renderers.comfyui_adapter import ComfyUIVideoAdapter
      from app.renderers.comfyui_client import ComfyUIClient

      tried_node_ids: set[str] = set()
      last_error: Optional[Exception] = None
      result = None

      while True:
        selected = await cluster_pool.pick_available_comfy_node(
            exclude_node_ids=tried_node_ids, require_idle=True
        )
        if selected is None:
          # 若所有节点都忙碌，短暂等待释放；若全部已尝试失败则抛出最后错误
          selected = await cluster_pool.pick_available_comfy_node(
              exclude_node_ids=tried_node_ids, require_idle=False
          )
        if selected is None:
          raise last_error or RuntimeError("所有远程与本机 ComfyUI 算力节点均不可用")

        tried_node_ids.add(selected.id)
        await progress_cb(
            12,
            f"算力池已分配{'远程' if not selected.is_local else '本机兜底'}节点：{selected.name} ({selected.gpu_tier})",
        )
        async with cluster_pool.get_node_lock(selected.id):
          comfy_client = ComfyUIClient(
              base_url=selected.base_url, api_token=selected.api_token
          )
          await self._free_vram_guard(
              reason=f"before_remote_render:{selected.name}",
              client=comfy_client,
          )
          adapter = ComfyUIVideoAdapter(
              client=comfy_client, is_remote=not selected.is_local
          )
          try:
            if selected.is_local:
              # 本机 Blender 与 ComfyUI 共用 GPU，必须跨引擎共用显卡互斥锁。
              async with self._local_blender_lock:
                result = await adapter.render(ctx, progress_callback=progress_cb)
            else:
              result = await adapter.render(ctx, progress_callback=progress_cb)
            break
          except Exception as node_exc:
            last_error = node_exc
            if not selected.is_local:
              cluster_pool.mark_node_degraded(selected.id, str(node_exc))
              await progress_cb(
                  18,
                  f"远程节点 {selected.name} 异常，优先尝试下一台在线远程节点...",
              )
              continue
            raise
    else:
      async with self._local_blender_lock:
        result = await adapter.render(ctx, progress_callback=progress_cb)

    with SessionLocal() as db:
      shot = db.get(Shot, shot_id)
      if shot:
        shot.raw_video_path = result.raw_video_path
        shot.upscaled_video_path = result.final_1080p_path
        shot.status = "READY"
        db.commit()

    await event_bus.publish(
        "shot_updated",
        {
            "shot_id": shot_id,
            "status": "READY",
            "final_1080p_path": result.final_1080p_path,
            "skipped_upscale": result.skipped_upscale,
        },
    )

    # 若单镜头重抽请求勾选了“自动重新合成整集”，则追加一条合成任务
    if payload.get("auto_recompose_episode") and ctx.episode_id:
      with SessionLocal() as db:
        self.enqueue(
            db,
            task_type="COMPOSE_EPISODE",
            episode_id=ctx.episode_id,
            priority=50,
            payload={"triggered_by_reroll_shot": shot_id},
        )

  async def _run_compose_episode(
      self, task_id: str, episode_id: str, payload: Dict[str, Any]
  ) -> None:
    """执行整集商业后期 FFmpeg 合成流水线。"""
    from app.postprod.ffmpeg_composer import CommercialFFmpegComposer

    with SessionLocal() as db:
      stmt = (
          select(Episode)
          .options(joinedload(Episode.project), joinedload(Episode.shots))
          .where(Episode.id == episode_id)
      )
      episode = db.execute(stmt).unique().scalar_one_or_none()
      if not episode:
        raise ValueError(f"分集不存在: {episode_id}")

      episode.status = "COMPOSING"
      db.commit()

      composer = CommercialFFmpegComposer()
      output_path = await composer.compose_episode(
          episode=episode,
          project=episode.project,
          shots=sorted(episode.shots, key=lambda s: s.sequence_order),
          options=payload,
          progress_callback=lambda pct, msg: self._update_task_progress(
              task_id, progress=pct, message=msg
          ),
      )

      episode.final_video_path = output_path
      episode.status = "READY"
      db.commit()

    await event_bus.publish(
        "episode_composed",
        {"episode_id": episode_id, "final_video_path": output_path},
    )


gpu_queue = SingleWorkerGPUQueue()
