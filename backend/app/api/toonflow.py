"""Toonflow-app 上游无限画布双向桥接 API 路由。"""

from typing import Any, Dict, List

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.integrations.toonflow_bridge import (
    export_episode_to_toonflow_canvas,
    parse_toonflow_canvas_to_shots,
)
from app.models import Episode, ProjectActorCast, Shot
from app.schemas import ShotOut

router = APIRouter(prefix="/api/toonflow", tags=["Toonflow Upstream Bridge"])


@router.post(
    "/episodes/{episode_id}/import-canvas",
    response_model=List[ShotOut],
    status_code=status.HTTP_201_CREATED,
    summary="从 Toonflow-app 无限画布 JSON 一键导入分镜并自动匹配演员与渲染路由",
)
def import_toonflow_canvas(
    episode_id: str,
    canvas_json: Dict[str, Any] = Body(...),
    db: Session = Depends(get_db),
) -> List[Shot]:
  """解析标准 `toonflowCanvas` JSON，批量创建分镜并自动绑定剧组演员。"""
  episode = db.get(Episode, episode_id)
  if not episode:
    raise HTTPException(status_code=404, detail="目标分集不存在")

  casts = list(
      db.execute(
          select(ProjectActorCast)
          .options(joinedload(ProjectActorCast.actor))
          .where(ProjectActorCast.project_id == episode.project_id)
      )
      .scalars()
      .all()
  )
  existing_count = len(
      db.execute(select(Shot.id).where(Shot.episode_id == episode_id)).all()
  )

  try:
    parsed_shots = parse_toonflow_canvas_to_shots(
        canvas_json=canvas_json,
        casts=casts,
        start_sequence=existing_count + 1,
    )
  except ValueError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc

  if not parsed_shots:
    raise HTTPException(
        status_code=400, detail="画布中未解析出有效分镜节点，请检查节点内容"
    )

  created_ids: List[str] = []
  for item in parsed_shots:
    shot = Shot(episode_id=episode_id, **item)
    db.add(shot)
    db.flush()
    created_ids.append(shot.id)
  db.commit()

  stmt = (
      select(Shot)
      .options(joinedload(Shot.cast).joinedload(ProjectActorCast.actor))
      .where(Shot.id.in_(created_ids))
      .order_by(Shot.sequence_order.asc())
  )
  return list(db.execute(stmt).scalars().all())


@router.get(
    "/episodes/{episode_id}/export-canvas",
    summary="将当前分集分镜导出为 Toonflow-app 无限画布 JSON",
)
def export_toonflow_canvas(
    episode_id: str, db: Session = Depends(get_db)
) -> Dict[str, Any]:
  """导出可直接放入 `Toonflow-app` 工作区打开的标准画布 JSON。"""
  stmt = (
      select(Episode)
      .options(
          joinedload(Episode.shots)
          .joinedload(Shot.cast)
          .joinedload(ProjectActorCast.actor)
      )
      .where(Episode.id == episode_id)
  )
  episode = db.execute(stmt).unique().scalar_one_or_none()
  if not episode:
    raise HTTPException(status_code=404, detail="分集不存在")

  return export_episode_to_toonflow_canvas(episode, list(episode.shots))


@router.post(
    "/provider/generate-video",
    summary="Toonflow 自定义 Provider 直连：提交单镜视频任务至 8GB 串行队列",
)
def provider_submit_video(
    body: Dict[str, Any] = Body(...),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
  """供 Toonflow `localDramaStudioProvider.ts` 的 `generateVideo` 调用。

  自动识别 prompt 中提到的全局演员艺名，将任务安全排入 8GB 单卡串行队列。
  """
  from app.models import ActorAsset, Project, ProjectActorCast
  from app.queue.gpu_queue import gpu_queue

  model_id = str(body.get("model") or "local-blender-eevee-1080p")
  prompt = str(body.get("prompt") or "").strip()
  duration = max(1.5, min(5.0, float(body.get("duration") or 2.5)))

  engine_map = {
      "local-blender-eevee-1080p": "BLENDER_EEVEE",
      "local-wan21-480p-upscale-1080p": "COMFYUI_WAN_I2V",
      "local-minimax-h3-480p-upscale-1080p": "COMFYUI_MINIMAX_H3",
      "local-liveportrait-upscale-1080p": "COMFYUI_LIVEPORTRAIT",
  }
  render_engine = engine_map.get(model_id, "BLENDER_EEVEE")

  # 确保存在一个默认 Toonflow 直连承接项目与分集
  proj = db.execute(
      select(Project).where(Project.title == "Toonflow 直连渲染队列")
  ).scalar_one_or_none()
  if not proj:
    proj = Project(title="Toonflow 直连渲染队列", genre="Toonflow联动")
    db.add(proj)
    db.flush()

  ep = db.execute(
      select(Episode).where(
          Episode.project_id == proj.id, Episode.episode_number == 1
      )
  ).scalar_one_or_none()
  if not ep:
    ep = Episode(project_id=proj.id, episode_number=1, title="画布直连分镜池")
    db.add(ep)
    db.flush()

  # 自动匹配全局演员库艺名（若 prompt 含艺名则自动创建/复用本剧 Cast）
  matched_cast_id = None
  if prompt:
    actors = list(db.execute(select(ActorAsset)).scalars().all())
    for actor in actors:
      if actor.stage_name and actor.stage_name in prompt:
        cast = db.execute(
            select(ProjectActorCast).where(
                ProjectActorCast.project_id == proj.id,
                ProjectActorCast.actor_id == actor.id,
            )
        ).scalar_one_or_none()
        if not cast:
          cast = ProjectActorCast(
              project_id=proj.id,
              actor_id=actor.id,
              role_name=actor.stage_name,
          )
          db.add(cast)
          db.flush()
        matched_cast_id = cast.id
        break

  seq = (
      len(db.execute(select(Shot.id).where(Shot.episode_id == ep.id)).all()) + 1
  )
  shot = Shot(
      episode_id=ep.id,
      sequence_order=seq,
      cast_id=matched_cast_id,
      render_engine=render_engine,
      is_golden_3s=(render_engine == "COMFYUI_WAN_I2V"),
      action_prompt=prompt,
      dialogue_text=str(body.get("dialogue") or ""),
      max_duration_sec=duration,
      status="QUEUED",
  )
  db.add(shot)
  db.flush()

  task = gpu_queue.enqueue(
      db,
      task_type="RENDER_SHOT",
      shot_id=shot.id,
      episode_id=ep.id,
      priority=20,
      payload={"source": "toonflow_provider", "model": model_id},
  )
  return {
      "taskId": task.id,
      "shotId": shot.id,
      "status": task.status,
      "renderEngine": render_engine,
  }


@router.get(
    "/provider/task/{task_id}",
    summary="Toonflow 自定义 Provider 轮询/断线恢复任务状态",
)
def provider_poll_task(
    task_id: str, db: Session = Depends(get_db)
) -> Dict[str, Any]:
  """供 Toonflow Provider `generateVideo` 轮询与 `resumeTask` 断线恢复调用。"""
  from app.models import RenderTask

  task = db.get(RenderTask, task_id)
  if not task:
    raise HTTPException(status_code=404, detail="任务不存在")

  video_url = ""
  if task.status == "COMPLETED" and task.shot_id:
    shot = db.get(Shot, task.shot_id)
    if shot and (shot.upscaled_video_path or shot.raw_video_path):
      rel = shot.upscaled_video_path or shot.raw_video_path
      video_url = f"/media/{rel}"

  return {
      "taskId": task.id,
      "status": task.status,
      "progress": task.progress,
      "error": task.error_message,
      "videoUrl": video_url,
  }


@router.post(
    "/provider/generate-audio",
    summary="Toonflow 自定义 Provider 直连：多引擎本地 TTS 语音生成",
)
async def provider_generate_audio(
    body: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
  """供 Toonflow `localDramaStudioProvider.ts` 的 `generateAudio` 调用。"""
  import uuid
  from app.audio.tts_service import tts_service
  from app.config import settings

  text = str(body.get("text") or body.get("prompt") or "").strip()
  model_id = str(body.get("model") or "local-tts-cosyvoice2")
  voice = str(body.get("voice") or "")

  provider = "fish_speech" if "fish" in model_id else "cosyvoice2"
  out_wav = settings.asset_dir / "audio" / "toonflow_direct" / f"{uuid.uuid4().hex}.wav"
  await tts_service.synthesize(
      text=text, provider=provider, voice_id=voice, output_path=out_wav
  )
  rel = out_wav.relative_to(settings.data_dir).as_posix()
  return {"audioUrl": f"/media/{rel}", "mimeType": "audio/wav"}


@router.post(
    "/provider/generate-image",
    summary="Toonflow 自定义 Provider 直连：本地 ComfyUI 8GB / OmniRoute 双通道生图",
)
async def provider_generate_image(
    body: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
  """供 Toonflow `localDramaStudio4060.ts` 的 `generateImage` 调用。"""
  import uuid
  from app.renderers.image_gen_service import image_gen_service

  prompt = str(body.get("prompt") or "").strip()
  if not prompt:
    raise HTTPException(status_code=400, detail="生图提示词 prompt 不能为空")

  model_id = str(body.get("model") or "local-comfyui-image-8g")
  provider_override = "omniroute" if "omniroute" in model_id else "comfyui"
  rel_out = f"assets/toonflow_gen/{uuid.uuid4().hex}.png"
  res = await image_gen_service.generate_image(
      subject_prompt=prompt,
      output_rel_path=rel_out,
      kind="keyframe",
      provider_override=provider_override,
  )
  if res.get("status") != "GENERATED" or not res.get("image_path"):
    raise HTTPException(
        status_code=503,
        detail=res.get("message") or "本地/OmniRoute 图像生成失败",
    )
  return {"imageUrl": f"/media/{res['image_path']}", "mimeType": "image/png"}
