"""全局跨剧演员资产库（Actor Hub）REST API。

提供：
- 演员资产 CRUD（支持人设、三视图、LoRA、商用 TTS 音色、3D 模型与商用版权备注）
- 演员资产文件安全上传（定妆照 / 三视图 / LoRA / .vrm / .fbx）
- 演员资产包 JSON 批量导出与导入（跨机器/团队复用数字艺人矩阵）
"""

from datetime import datetime, timezone
from pathlib import Path
from typing import List

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import ActorAsset
from app.schemas import (
    ActorAssetCreate,
    ActorAssetOut,
    ActorAssetUpdate,
    ActorBundleExport,
)
from app.security import sanitize_upload_filename

router = APIRouter(prefix="/api/actors", tags=["Global Actor Hub"])


@router.get("", response_model=List[ActorAssetOut], summary="查询全局演员库列表")
def list_actors(
    keyword: str = Query(default="", description="按艺名或提示词模糊检索"),
    db: Session = Depends(get_db),
) -> List[ActorAsset]:
  """返回全局所有可跨剧复用的数字演员资产。"""
  stmt = select(ActorAsset).order_by(ActorAsset.created_at.desc())
  if keyword.strip():
    pattern = f"%{keyword.strip()}%"
    stmt = stmt.where(
        ActorAsset.stage_name.ilike(pattern)
        | ActorAsset.base_prompt.ilike(pattern)
    )
  return list(db.execute(stmt).scalars().all())


@router.post(
    "",
    response_model=ActorAssetOut,
    status_code=status.HTTP_201_CREATED,
    summary="创建全局演员资产",
)
def create_actor(
    body: ActorAssetCreate, db: Session = Depends(get_db)
) -> ActorAsset:
  """向全局数字艺人矩阵新增一名演员。"""
  actor = ActorAsset(**body.model_dump())
  db.add(actor)
  try:
    db.commit()
  except IntegrityError as exc:
    db.rollback()
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"艺名 '{body.stage_name}' 已存在，请使用唯一艺名。",
    ) from exc
  db.refresh(actor)
  return actor


@router.get("/export/bundle", response_model=ActorBundleExport, summary="导出演员资产包")
def export_actor_bundle(db: Session = Depends(get_db)) -> ActorBundleExport:
  """将全局演员库导出为可迁移的标准化 JSON 资产包。"""
  actors = list(
      db.execute(select(ActorAsset).order_by(ActorAsset.stage_name.asc()))
      .scalars()
      .all()
  )
  return ActorBundleExport(
      exported_at=datetime.now(timezone.utc),
      actors=[
          ActorAssetCreate.model_validate(actor, from_attributes=True)
          for actor in actors
      ],
  )


@router.post("/import/bundle", summary="导入演员资产包")
def import_actor_bundle(
    bundle: ActorBundleExport,
    overwrite_existing: bool = Query(default=False, description="同名艺名是否覆盖"),
    db: Session = Depends(get_db),
) -> dict:
  """批量导入演员资产包，自动执行商用版权协议校验。"""
  created = 0
  updated = 0
  skipped = 0

  for item in bundle.actors:
    existing = db.execute(
        select(ActorAsset).where(ActorAsset.stage_name == item.stage_name)
    ).scalar_one_or_none()
    if existing:
      if overwrite_existing:
        for field, value in item.model_dump().items():
          setattr(existing, field, value)
        updated += 1
      else:
        skipped += 1
    else:
      db.add(ActorAsset(**item.model_dump()))
      created += 1

  db.commit()
  return {
      "created": created,
      "updated": updated,
      "skipped": skipped,
      "total": len(bundle.actors),
  }


@router.get("/{actor_id}", response_model=ActorAssetOut, summary="获取单个演员详情")
def get_actor(actor_id: str, db: Session = Depends(get_db)) -> ActorAsset:
  """按 ID 查询单个演员资产。"""
  actor = db.get(ActorAsset, actor_id)
  if not actor:
    raise HTTPException(status_code=404, detail="演员资产不存在")
  return actor


@router.patch("/{actor_id}", response_model=ActorAssetOut, summary="更新演员资产")
def update_actor(
    actor_id: str, body: ActorAssetUpdate, db: Session = Depends(get_db)
) -> ActorAsset:
  """局部更新演员资产字段。"""
  actor = db.get(ActorAsset, actor_id)
  if not actor:
    raise HTTPException(status_code=404, detail="演员资产不存在")

  for field, value in body.model_dump(exclude_unset=True).items():
    setattr(actor, field, value)

  try:
    db.commit()
  except IntegrityError as exc:
    db.rollback()
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="更新失败：艺名与其他演员冲突。",
    ) from exc
  db.refresh(actor)
  return actor


@router.delete("/{actor_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除演员资产")
def delete_actor(actor_id: str, db: Session = Depends(get_db)) -> None:
  """删除全局演员（若已被短剧选角引用则拦截保护）。"""
  actor = db.get(ActorAsset, actor_id)
  if not actor:
    raise HTTPException(status_code=404, detail="演员资产不存在")
  try:
    db.delete(actor)
    db.commit()
  except IntegrityError as exc:
    db.rollback()
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="该演员已被短剧项目选角引用，请先解除剧组绑定再删除。",
    ) from exc


@router.post("/{actor_id}/upload", summary="上传演员资产文件")
async def upload_actor_file(
    actor_id: str,
    slot: str = Query(
        ...,
        description="资产槽位：portrait / front / side / back / expression / lora / model_3d",
    ),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> dict:
  """安全上传并绑定演员的定妆照、三视图、LoRA 或 3D 模型文件。"""
  slot_to_column = {
      "portrait": "portrait_path",
      "front": "turnaround_front_path",
      "side": "turnaround_side_path",
      "back": "turnaround_back_path",
      "expression": "expression_sheet_path",
      "lora": "lora_path",
      "model_3d": "model_3d_path",
  }
  if slot not in slot_to_column:
    raise HTTPException(
        status_code=400,
        detail=f"非法槽位 '{slot}'，允许值: {sorted(slot_to_column.keys())}",
    )

  actor = db.get(ActorAsset, actor_id)
  if not actor:
    raise HTTPException(status_code=404, detail="演员资产不存在")

  safe_name = sanitize_upload_filename(file.filename or "")
  actor_dir = settings.asset_dir / "actors" / actor.id
  actor_dir.mkdir(parents=True, exist_ok=True)
  target_path: Path = actor_dir / safe_name

  max_bytes = settings.max_upload_size_mb * 1024 * 1024
  written = 0
  with target_path.open("wb") as out_file:
    while chunk := await file.read(1024 * 1024):
      written += len(chunk)
      if written > max_bytes:
        out_file.close()
        target_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=413,
            detail=f"文件超过单文件大小上限 ({settings.max_upload_size_mb}MB)",
        )
      out_file.write(chunk)

  rel_path = target_path.relative_to(settings.data_dir).as_posix()
  setattr(actor, slot_to_column[slot], rel_path)
  if slot == "model_3d":
    ext = target_path.suffix.lower().lstrip(".")
    if ext in ("vrm", "fbx"):
      actor.model_3d_format = ext
  db.commit()
  return {
      "actor_id": actor.id,
      "slot": slot,
      "relative_path": rel_path,
      "size_bytes": written,
  }


@router.post("/{actor_id}/generate-portrait", summary="一键按题材风格生成演员基础定妆照")
async def generate_actor_portrait(
    actor_id: str,
    genre: str = Query(default="", description="题材风格，如 古装权谋 / 都市爱情 / 二次元动漫 / 玄幻修仙"),
    db: Session = Depends(get_db),
) -> dict:
  """调用通用 ImageGenService 生成 9:16 演员定妆照并自动回填 `portrait_path`。"""
  from app.renderers.image_gen_service import image_gen_service

  actor = db.get(ActorAsset, actor_id)
  if not actor:
    raise HTTPException(status_code=404, detail="演员资产不存在")

  subject = ", ".join(
      p
      for p in (actor.lora_trigger_word, actor.base_prompt, actor.age_range)
      if (p or "").strip()
  ) or actor.stage_name
  rel_out = f"assets/actors/{actor.id}/portrait_auto.png"
  res = await image_gen_service.generate_image(
      subject_prompt=subject,
      output_rel_path=rel_out,
      genre=genre,
      negative_prompt=actor.negative_prompt or "",
      kind="portrait",
  )
  if res["status"] == "GENERATED" and res.get("image_path"):
    actor.portrait_path = res["image_path"]
    db.commit()
  return {"actor_id": actor.id, **res}


@router.post("/{actor_id}/sync-toonflow-assets", summary="一键同步演员定妆照至 Toonflow 本地素材库")
def sync_actor_to_toonflow_assets(
    actor_id: str, db: Session = Depends(get_db)
) -> dict:
  """将全局演员的定妆照与三视图复制到 Toonflow 本地数据目录，打通双边素材库。"""
  import shutil
  from app.security import resolve_safe_path

  actor = db.get(ActorAsset, actor_id)
  if not actor:
    raise HTTPException(status_code=404, detail="演员资产不存在")

  src_rel = actor.portrait_path or actor.turnaround_front_path
  if not src_rel:
    raise HTTPException(status_code=400, detail="该演员尚未配置定妆照，请先生成或上传定妆照")

  src_abs = resolve_safe_path(src_rel)
  if not src_abs.exists():
    raise HTTPException(status_code=404, detail="演员定妆照文件不存在")

  workspace_root = Path(__file__).resolve().parents[3]
  toonflow_actor_dir = (
      workspace_root
      / "third_party"
      / "Toonflow-app"
      / "data"
      / "assets"
      / "全局演员库"
  )
  toonflow_actor_dir.mkdir(parents=True, exist_ok=True)
  safe_stage = "".join(
      c for c in actor.stage_name if c.isalnum() or c in ("_", "-")
  ) or actor.id[:8]
  dst_file = toonflow_actor_dir / f"{safe_stage}{src_abs.suffix.lower()}"
  shutil.copy2(src_abs, dst_file)

  return {
      "actor_id": actor.id,
      "stage_name": actor.stage_name,
      "synced_path": str(dst_file),
      "message": f"已将「{actor.stage_name}」同步至 Toonflow 素材库 → 全局演员库/{dst_file.name}",
  }
