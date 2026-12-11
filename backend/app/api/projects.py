"""短剧项目、选角换装映射（ProjectActorCast）、分集、分镜及单镜头重抽 API。"""

from typing import List

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import ActorAsset, Episode, Project, ProjectActorCast, Shot
from app.queue.gpu_queue import gpu_queue
from app.security import save_uploaded_image
from app.schemas import (
    ComposeEpisodeRequest,
    EpisodeCreate,
    EpisodeOut,
    ProjectActorCastCreate,
    ProjectActorCastOut,
    ProjectCreate,
    ProjectOut,
    RenderTaskOut,
    RerollShotRequest,
    ShotCreate,
    ShotOut,
    ShotUpdate,
)

router = APIRouter(prefix="/api/projects", tags=["Projects & Storyboard"])


@router.get("", response_model=List[ProjectOut], summary="查询短剧项目列表")
def list_projects(db: Session = Depends(get_db)) -> List[Project]:
  return list(
      db.execute(select(Project).order_by(Project.created_at.desc()))
      .scalars()
      .all()
  )


@router.post(
    "",
    response_model=ProjectOut,
    status_code=status.HTTP_201_CREATED,
    summary="创建商业短剧项目",
)
def create_project(
    body: ProjectCreate, db: Session = Depends(get_db)
) -> Project:
  project = Project(**body.model_dump())
  db.add(project)
  db.commit()
  db.refresh(project)
  return project


@router.delete(
    "/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除短剧项目（级联清理其分集、分镜与剧组选角）",
)
def delete_project(project_id: str, db: Session = Depends(get_db)) -> None:
  project = db.get(Project, project_id)
  if not project:
    raise HTTPException(status_code=404, detail="短剧项目不存在")
  db.delete(project)
  db.commit()


@router.get(
    "/{project_id}/casts",
    response_model=List[ProjectActorCastOut],
    summary="查询剧组选角与换装覆写表",
)
def list_project_casts(
    project_id: str, db: Session = Depends(get_db)
) -> List[ProjectActorCast]:
  stmt = (
      select(ProjectActorCast)
      .options(joinedload(ProjectActorCast.actor))
      .where(ProjectActorCast.project_id == project_id)
      .order_by(ProjectActorCast.is_lead.desc(), ProjectActorCast.created_at.asc())
  )
  return list(db.execute(stmt).scalars().all())


@router.post(
    "/{project_id}/casts",
    response_model=ProjectActorCastOut,
    status_code=status.HTTP_201_CREATED,
    summary="从全局演员库指派演员并配置剧内换装/改名覆写",
)
def bind_actor_to_project(
    project_id: str,
    body: ProjectActorCastCreate,
    db: Session = Depends(get_db),
) -> ProjectActorCast:
  """实现跨剧复用“换装/改名不换脸”的核心映射接口。"""
  if not db.get(Project, project_id):
    raise HTTPException(status_code=404, detail="短剧项目不存在")
  if not db.get(ActorAsset, body.actor_id):
    raise HTTPException(status_code=404, detail="全局演员资产不存在")

  cast = ProjectActorCast(project_id=project_id, **body.model_dump())
  db.add(cast)
  try:
    db.commit()
  except IntegrityError as exc:
    db.rollback()
    raise HTTPException(
        status_code=409,
        detail=f"该剧内已存在角色名 '{body.role_name}'",
    ) from exc

  stmt = (
      select(ProjectActorCast)
      .options(joinedload(ProjectActorCast.actor))
      .where(ProjectActorCast.id == cast.id)
  )
  return db.execute(stmt).scalar_one()


@router.get(
    "/{project_id}/episodes",
    response_model=List[EpisodeOut],
    summary="查询项目下的分集列表",
)
def list_episodes(
    project_id: str, db: Session = Depends(get_db)
) -> List[Episode]:
  stmt = (
      select(Episode)
      .where(Episode.project_id == project_id)
      .order_by(Episode.episode_number.asc())
  )
  return list(db.execute(stmt).scalars().all())


@router.post(
    "/{project_id}/episodes",
    response_model=EpisodeOut,
    status_code=status.HTTP_201_CREATED,
    summary="创建分集",
)
def create_episode(
    project_id: str, body: EpisodeCreate, db: Session = Depends(get_db)
) -> Episode:
  if not db.get(Project, project_id):
    raise HTTPException(status_code=404, detail="短剧项目不存在")
  episode = Episode(project_id=project_id, **body.model_dump())
  db.add(episode)
  try:
    db.commit()
  except IntegrityError as exc:
    db.rollback()
    raise HTTPException(
        status_code=409,
        detail=f"第 {body.episode_number} 集已存在",
    ) from exc
  db.refresh(episode)
  return episode


@router.delete(
    "/episodes/{episode_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除分集（级联删除该集分镜）",
)
def delete_episode(episode_id: str, db: Session = Depends(get_db)) -> None:
  episode = db.get(Episode, episode_id)
  if not episode:
    raise HTTPException(status_code=404, detail="分集不存在")
  db.delete(episode)
  db.commit()


@router.get(
    "/episodes/{episode_id}/shots",
    response_model=List[ShotOut],
    summary="查询分集分镜列表（含关联演员与渲染路由）",
)
def list_shots(episode_id: str, db: Session = Depends(get_db)) -> List[Shot]:
  stmt = (
      select(Shot)
      .options(joinedload(Shot.cast).joinedload(ProjectActorCast.actor))
      .where(Shot.episode_id == episode_id)
      .order_by(Shot.sequence_order.asc())
  )
  return list(db.execute(stmt).scalars().all())


@router.post(
    "/episodes/{episode_id}/shots",
    response_model=ShotOut,
    status_code=status.HTTP_201_CREATED,
    summary="新增分镜（自动识别黄金前3秒高燃引擎路由）",
)
def create_shot(
    episode_id: str, body: ShotCreate, db: Session = Depends(get_db)
) -> Shot:
  if not db.get(Episode, episode_id):
    raise HTTPException(status_code=404, detail="分集不存在")

  data = body.model_dump()
  # 若标记为黄金前3秒但未手动指定 AI 引擎，默认优先路由至 Wan2.1 高燃图生视频
  if data["is_golden_3s"] and data["render_engine"] == "BLENDER_EEVEE":
    data["render_engine"] = "COMFYUI_WAN_I2V"

  shot = Shot(episode_id=episode_id, **data)
  db.add(shot)
  db.commit()
  stmt = (
      select(Shot)
      .options(joinedload(Shot.cast).joinedload(ProjectActorCast.actor))
      .where(Shot.id == shot.id)
  )
  return db.execute(stmt).scalar_one()


@router.patch(
    "/shots/{shot_id}", response_model=ShotOut, summary="更新分镜参数或切换演员/引擎"
)
def update_shot(
    shot_id: str, body: ShotUpdate, db: Session = Depends(get_db)
) -> Shot:
  shot = db.get(Shot, shot_id)
  if not shot:
    raise HTTPException(status_code=404, detail="分镜不存在")
  for field, value in body.model_dump(exclude_unset=True).items():
    setattr(shot, field, value)
  db.commit()

  stmt = (
      select(Shot)
      .options(joinedload(Shot.cast).joinedload(ProjectActorCast.actor))
      .where(Shot.id == shot.id)
  )
  return db.execute(stmt).scalar_one()


@router.delete(
    "/shots/{shot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除单个分镜",
)
def delete_shot(shot_id: str, db: Session = Depends(get_db)) -> None:
  shot = db.get(Shot, shot_id)
  if not shot:
    raise HTTPException(status_code=404, detail="分镜不存在")
  db.delete(shot)
  db.commit()


@router.post(
    "/shots/{shot_id}/render",
    response_model=RenderTaskOut,
    summary="提交单分镜渲染任务至单卡串行队列",
)
def enqueue_shot_render(
    shot_id: str, db: Session = Depends(get_db)
) -> object:
  shot = db.get(Shot, shot_id)
  if not shot:
    raise HTTPException(status_code=404, detail="分镜不存在")
  shot.status = "QUEUED"
  db.commit()
  return gpu_queue.enqueue(
      db,
      task_type="RENDER_SHOT",
      shot_id=shot.id,
      episode_id=shot.episode_id,
      priority=50 if shot.is_golden_3s else 100,
      payload={"revision": shot.revision},
  )


@router.post(
    "/shots/{shot_id}/reroll",
    response_model=RenderTaskOut,
    summary="单镜头局部重抽（防废片拦截，高优先级插队）",
)
def reroll_single_shot(
    shot_id: str,
    body: RerollShotRequest,
    db: Session = Depends(get_db),
) -> object:
  """针对单个崩坏镜头独立重跑并局部替换，无需整集重新生成。"""
  shot = db.get(Shot, shot_id)
  if not shot:
    raise HTTPException(status_code=404, detail="分镜不存在")

  if body.render_engine:
    shot.render_engine = body.render_engine
  if body.override_prompt is not None:
    shot.action_prompt = body.override_prompt

  shot.revision += 1
  shot.status = "QUEUED"
  db.commit()

  return gpu_queue.enqueue(
      db,
      task_type="RENDER_SHOT",
      shot_id=shot.id,
      episode_id=shot.episode_id,
      priority=10,  # 单镜头重抽置顶优先执行
      payload={
          "revision": shot.revision,
          "seed": body.seed,
          "is_reroll": True,
          "auto_recompose_episode": body.auto_recompose_episode,
      },
  )


@router.post(
    "/episodes/{episode_id}/render-all",
    response_model=List[RenderTaskOut],
    summary="批量将整集分镜按序排入单卡串行队列",
)
def enqueue_episode_all_shots(
    episode_id: str, db: Session = Depends(get_db)
) -> list:
  episode = db.get(Episode, episode_id)
  if not episode:
    raise HTTPException(status_code=404, detail="分集不存在")

  shots = list(
      db.execute(
          select(Shot)
          .where(Shot.episode_id == episode_id)
          .order_by(Shot.sequence_order.asc())
      )
      .scalars()
      .all()
  )
  if not shots:
    raise HTTPException(status_code=400, detail="当前分集尚无分镜")

  tasks = []
  for shot in shots:
    shot.status = "QUEUED"
    task = gpu_queue.enqueue(
        db,
        task_type="RENDER_SHOT",
        shot_id=shot.id,
        episode_id=episode_id,
        priority=50 if shot.is_golden_3s else 100,
        payload={"revision": shot.revision},
    )
    tasks.append(task)
  return tasks


@router.post(
    "/episodes/{episode_id}/compose",
    response_model=RenderTaskOut,
    summary="提交商业短剧 FFmpeg 整集母带合成任务",
)
def enqueue_episode_compose(
    episode_id: str,
    body: ComposeEpisodeRequest,
    db: Session = Depends(get_db),
) -> object:
  episode = db.get(Episode, episode_id)
  if not episode:
    raise HTTPException(status_code=404, detail="分集不存在")
  return gpu_queue.enqueue(
      db,
      task_type="COMPOSE_EPISODE",
      episode_id=episode_id,
      priority=80,
      payload=body.model_dump(),
  )


@router.post(
    "/shots/{shot_id}/qa",
    summary="执行单镜头自动化视觉废片质检（Visual QA）",
)
async def run_shot_visual_qa(
    shot_id: str, db: Session = Depends(get_db)
) -> dict:
  """对单镜头渲染产物执行黑屏/静止卡死/1080x1920规格质检，零显存占用。"""
  from app.qa.visual_qa import visual_qa_checker
  from app.security import resolve_safe_path

  shot = db.get(Shot, shot_id)
  if not shot:
    raise HTTPException(status_code=404, detail="分镜不存在")
  target_rel = shot.upscaled_video_path or shot.raw_video_path
  if not target_rel:
    raise HTTPException(status_code=400, detail="该分镜尚未生成视频，无法质检")

  report = await visual_qa_checker.inspect_video(resolve_safe_path(target_rel))
  if not report.passed:
    shot.status = "QA_FAILED"
    db.commit()
  return {
      "shot_id": shot.id,
      "passed": report.passed,
      "score": report.score,
      "width": report.width,
      "height": report.height,
      "fps": report.fps,
      "duration_sec": report.duration_sec,
      "black_segments": report.black_segments,
      "freeze_segments": report.freeze_segments,
      "issues": report.issues,
  }


@router.post(
    "/episodes/{episode_id}/generate-tts",
    summary="整集一键批量 TTS 配音（按演员专属音色自动路由 CosyVoice2 / Fish Speech）",
)
async def generate_episode_batch_tts(
    episode_id: str, db: Session = Depends(get_db)
) -> dict:
  """遍历整集分镜，自动读取每镜演员的 TTS 引擎与音色 ID 批量合成配音并回填。"""
  from app.audio.tts_service import tts_service
  from app.config import settings

  stmt = (
      select(Shot)
      .options(joinedload(Shot.cast).joinedload(ProjectActorCast.actor))
      .where(Shot.episode_id == episode_id)
      .order_by(Shot.sequence_order.asc())
  )
  shots = list(db.execute(stmt).scalars().all())
  if not shots:
    raise HTTPException(status_code=404, detail="分集不存在或无分镜")

  generated = 0
  errors = []
  for shot in shots:
    if not (shot.dialogue_text or "").strip():
      continue
    actor = shot.cast.actor if shot.cast else None
    provider = actor.tts_provider if actor else "cosyvoice2"
    voice_id = actor.tts_voice_id if actor else ""
    out_wav = (
        settings.asset_dir
        / "audio"
        / episode_id
        / f"shot_{shot.sequence_order:03d}_{shot.id[:8]}.wav"
    )
    try:
      await tts_service.synthesize(
          text=shot.dialogue_text,
          provider=provider,
          voice_id=voice_id,
          output_path=out_wav,
      )
      shot.audio_tts_path = out_wav.relative_to(settings.data_dir).as_posix()
      generated += 1
    except Exception as exc:
      errors.append({"shot_id": shot.id, "error": str(exc)})

  db.commit()
  return {"episode_id": episode_id, "generated": generated, "errors": errors}


@router.post(
    "/episodes/{episode_id}/breakdown-novel",
    response_model=List[ShotOut],
    status_code=status.HTTP_201_CREATED,
    summary="调用官方 google-antigravity SDK 将小说原文一键拆镜并入库",
)
async def breakdown_novel_to_shots(
    episode_id: str,
    body: dict,
    db: Session = Depends(get_db),
) -> List[Shot]:
  """接收小说原文，调用官方 Antigravity Python SDK 自动拆解分镜、匹配剧组演员并落库。"""
  from app.agents.novel_director import breakdown_novel_with_antigravity

  episode = db.get(Episode, episode_id)
  if not episode:
    raise HTTPException(status_code=404, detail="分集不存在")

  novel_text = str(body.get("novel_text") or "").strip()
  target_shots = max(2, min(20, int(body.get("target_shot_count") or 8)))
  prefer_engine = str(body.get("prefer_h3_engine") or "COMFYUI_MINIMAX_H3")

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

  from app.agents.continuity_ledger import (
      dump_ledger,
      load_ledger,
      update_ledger_after_episode,
  )

  project = db.get(Project, episode.project_id)
  project_genre = project.genre if project else ""
  current_ledger = load_ledger(
      project.continuity_ledger_json if project else "{}"
  )

  try:
    parsed_shots = await breakdown_novel_with_antigravity(
        novel_text=novel_text,
        casts=casts,
        genre=project_genre,
        target_shot_count=target_shots,
        prefer_h3_engine=prefer_engine,
        start_sequence=existing_count + 1,
        continuity_ledger=current_ledger,
    )
  except ValueError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  except Exception as exc:
    raise HTTPException(
        status_code=502, detail=f"Antigravity SDK 拆镜调用失败: {exc}"
    ) from exc

  created_ids: List[str] = []
  for item in parsed_shots:
    shot = Shot(episode_id=episode_id, **item)
    db.add(shot)
    db.flush()
    created_ids.append(shot.id)

  # 滚动更新跨章连戏记忆账本（供后续章节自动承接剧情、角色伤势/换装与尾镜锚点）
  if project and parsed_shots:
    cast_info = {
        c.id: {
            "role_name": c.role_name,
            "outfit": c.outfit_override_prompt
            or (c.actor.base_prompt if c.actor else ""),
        }
        for c in casts
    }
    updated_ledger = update_ledger_after_episode(
        current_ledger,
        episode_number=episode.episode_number,
        episode_title=episode.title,
        shots=parsed_shots,
        cast_id_to_info=cast_info,
        novel_excerpt=novel_text,
    )
    project.continuity_ledger_json = dump_ledger(updated_ledger)

  db.commit()

  stmt = (
      select(Shot)
      .options(joinedload(Shot.cast).joinedload(ProjectActorCast.actor))
      .where(Shot.id.in_(created_ids))
      .order_by(Shot.sequence_order.asc())
  )
  return list(db.execute(stmt).scalars().all())


@router.get("/skills/catalog", summary="查询已发现的外部多风格 Skill 与支持题材清单")
def get_skills_catalog() -> dict:
  """返回动态扫描到的 Toonflow / manju-laoli-skill / 自定义 Skill 与多风格配置。"""
  from app.agents.skill_loader import STYLE_PROFILES, list_discovered_skills

  return {
      "styles": [
          {
              "style_key": p.style_key,
              "display_name": p.display_name,
              "visual_style_lock": p.visual_style_lock,
          }
          for p in STYLE_PROFILES.values()
      ],
      "discovered_skills": list_discovered_skills(),
  }


@router.get(
    "/{project_id}/continuity-ledger",
    summary="查询项目的跨章连戏记忆账本（Continuity Ledger）",
)
def get_project_continuity_ledger(
    project_id: str, db: Session = Depends(get_db)
) -> dict:
  """返回当前短剧的滚动前情提要、角色实时状态与上集尾镜锚点。"""
  from app.agents.continuity_ledger import load_ledger

  project = db.get(Project, project_id)
  if not project:
    raise HTTPException(status_code=404, detail="短剧项目不存在")
  return {
      "project_id": project.id,
      "ledger": load_ledger(project.continuity_ledger_json),
  }


@router.put(
    "/{project_id}/continuity-ledger",
    summary="手动修正项目的跨章连戏记忆账本",
)
def update_project_continuity_ledger(
    project_id: str, body: dict, db: Session = Depends(get_db)
) -> dict:
  """允许导演人工微调角色伤势/换装状态或前情提要。"""
  from app.agents.continuity_ledger import dump_ledger, load_ledger

  project = db.get(Project, project_id)
  if not project:
    raise HTTPException(status_code=404, detail="短剧项目不存在")

  normalized = load_ledger(dump_ledger(body if isinstance(body, dict) else {}))
  project.continuity_ledger_json = dump_ledger(normalized)
  db.commit()
  return {"project_id": project.id, "ledger": normalized}


@router.post(
    "/{project_id}/extract-characters",
    summary="从小说原文自动提取角色并一键入库全局演员库 + 绑定剧组选角",
)
async def extract_project_characters(
    project_id: str,
    body: dict,
    db: Session = Depends(get_db),
) -> dict:
  """调用官方 google-antigravity SDK + 动态资产 Skill 从任意题材小说提取角色资产。"""
  from app.agents.novel_director import extract_characters_with_antigravity

  project = db.get(Project, project_id)
  if not project:
    raise HTTPException(status_code=404, detail="短剧项目不存在")

  novel_text = str(body.get("novel_text") or "").strip()
  auto_create = bool(body.get("auto_create", True))

  existing_actors = list(db.execute(select(ActorAsset)).scalars().all())
  existing_actor_ids = {a.id for a in existing_actors}
  existing_casts = {
      c.role_name: c
      for c in db.execute(
          select(ProjectActorCast).where(
              ProjectActorCast.project_id == project_id
          )
      )
      .scalars()
      .all()
  }

  from app.agents.continuity_ledger import load_ledger

  try:
    extracted = await extract_characters_with_antigravity(
        novel_text=novel_text,
        genre=project.genre or "",
        existing_actors=existing_actors,
        continuity_ledger=load_ledger(project.continuity_ledger_json),
    )
  except ValueError as exc:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
  except Exception as exc:
    raise HTTPException(
        status_code=502, detail=f"小说角色提取失败: {exc}"
    ) from exc

  created_actors = 0
  created_casts = 0
  result_items = []

  if auto_create:
    for item in extracted["characters"]:
      role_name = item["role_name"]
      actor_id = item.get("matched_actor_id")
      if actor_id not in existing_actor_ids:
        # 按同名艺名复用，否则创建新的全局演员资产
        same_stage = db.execute(
            select(ActorAsset).where(ActorAsset.stage_name == role_name)
        ).scalar_one_or_none()
        if same_stage:
          actor_id = same_stage.id
        else:
          new_actor = ActorAsset(
              stage_name=role_name,
              gender=item["gender"],
              age_range=item["age_range"],
              base_prompt=item["base_prompt"],
              negative_prompt=item["negative_prompt"],
              license_type="COMMERCIAL_OWNED",
          )
          db.add(new_actor)
          db.flush()
          actor_id = new_actor.id
          existing_actor_ids.add(actor_id)
          created_actors += 1

      if role_name not in existing_casts:
        cast = ProjectActorCast(
            project_id=project_id,
            actor_id=actor_id,
            role_name=role_name,
            role_description=item["role_description"],
            outfit_override_prompt=item["outfit_override_prompt"],
            is_lead=item["is_lead"],
        )
        db.add(cast)
        db.flush()
        existing_casts[role_name] = cast
        created_casts += 1
      result_items.append({
          "role_name": role_name,
          "actor_id": actor_id,
          "cast_id": existing_casts[role_name].id,
          "outfit_override_prompt": item["outfit_override_prompt"],
      })
    db.commit()

  return {
      "project_id": project_id,
      "style_key": extracted["style_key"],
      "loaded_skills": extracted["loaded_skills"],
      "created_actors": created_actors,
      "created_casts": created_casts,
      "characters": result_items if auto_create else extracted["characters"],
  }


@router.post(
    "/{project_id}/casts/{cast_id}/generate-outfit",
    summary="为剧内角色一键生成专属造型/换装定妆照",
)
async def generate_cast_outfit_portrait(
    project_id: str,
    cast_id: str,
    db: Session = Depends(get_db),
) -> dict:
  """结合全局演员基础长相与本剧服装覆写生成角色定妆照并回填 `outfit_ref_image_path`。"""
  from app.renderers.image_gen_service import image_gen_service

  project = db.get(Project, project_id)
  cast = db.get(ProjectActorCast, cast_id)
  if not project or not cast or cast.project_id != project_id:
    raise HTTPException(status_code=404, detail="剧组选角记录不存在")

  actor = db.get(ActorAsset, cast.actor_id)
  subject = ", ".join(
      p
      for p in (
          actor.base_prompt if actor else "",
          cast.outfit_override_prompt,
          cast.role_description,
      )
      if (p or "").strip()
  ) or cast.role_name
  rel_out = f"assets/outfits/{project_id}/{cast.id}_outfit.png"
  res = await image_gen_service.generate_image(
      subject_prompt=subject,
      output_rel_path=rel_out,
      genre=project.genre or "",
      negative_prompt=(actor.negative_prompt if actor else ""),
      kind="portrait",
  )
  if res["status"] == "GENERATED" and res.get("image_path"):
    cast.outfit_ref_image_path = res["image_path"]
    db.commit()
  return {"cast_id": cast.id, **res}


@router.post(
    "/{project_id}/casts/{cast_id}/upload-outfit",
    summary="安全上传剧内角色定妆/换装参考图",
)
async def upload_cast_outfit_portrait(
    project_id: str,
    cast_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> dict:
  """安全校验图片魔数与大小并绑定到 `ProjectActorCast.outfit_ref_image_path`。"""

  cast = db.get(ProjectActorCast, cast_id)
  if not cast or cast.project_id != project_id:
    raise HTTPException(status_code=404, detail="剧组选角记录不存在")

  rel_path = await save_uploaded_image(file, subdir=f"outfits/{project_id}")
  cast.outfit_ref_image_path = rel_path
  db.commit()
  return {"cast_id": cast.id, "outfit_ref_image_path": rel_path}


@router.post(
    "/shots/{shot_id}/generate-keyframe",
    summary="两段式锁脸阶段一：为分镜生成高清关键帧首图",
)
async def generate_shot_keyframe(
    shot_id: str,
    db: Session = Depends(get_db),
) -> dict:
  """在生成视频前先生成分镜关键帧首图并回填 `Shot.keyframe_image_path`。"""
  from app.renderers.image_gen_service import image_gen_service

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
    raise HTTPException(status_code=404, detail="分镜不存在")

  genre = (
      shot.episode.project.genre
      if (shot.episode and shot.episode.project)
      else ""
  )
  actor = shot.cast.actor if shot.cast else None
  subject = ", ".join(
      p
      for p in (
          actor.base_prompt if actor else "",
          shot.cast.outfit_override_prompt if shot.cast else "",
          shot.action_prompt,
      )
      if (p or "").strip()
  )
  rel_out = f"assets/keyframes/{shot.episode_id}/shot_{shot.sequence_order:03d}_{shot.id[:8]}.png"
  res = await image_gen_service.generate_image(
      subject_prompt=subject,
      output_rel_path=rel_out,
      genre=genre,
      negative_prompt=(actor.negative_prompt if actor else ""),
      kind="keyframe",
  )
  if res["status"] == "GENERATED" and res.get("image_path"):
    shot.keyframe_image_path = res["image_path"]
    db.commit()
  return {"shot_id": shot.id, **res}


@router.post(
    "/shots/{shot_id}/upload-keyframe",
    summary="安全上传并锁定分镜关键帧首图（两段式锁脸）",
)
async def upload_shot_keyframe(
    shot_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> dict:
  """安全校验图片魔数与大小后锁定为 `Shot.keyframe_image_path`，渲染视频时将优先采用。"""

  shot = db.get(Shot, shot_id)
  if not shot:
    raise HTTPException(status_code=404, detail="分镜不存在")

  rel_path = await save_uploaded_image(file, subdir=f"keyframes/{shot.episode_id}")
  shot.keyframe_image_path = rel_path
  db.commit()
  return {"shot_id": shot.id, "keyframe_image_path": rel_path}


@router.get("/image-gen/config", summary="查询双通道生图配置（本地 ComfyUI / OmniRoute）")
def get_image_gen_config() -> dict:
  from app.renderers.image_gen_service import image_gen_service

  return image_gen_service.get_config(mask_key=True)


@router.put("/image-gen/config", summary="更新双通道生图配置（OmniRoute Base URL / Key / 模型）")
def update_image_gen_config(body: dict) -> dict:
  from app.renderers.image_gen_service import image_gen_service

  return image_gen_service.save_config(body if isinstance(body, dict) else {})
