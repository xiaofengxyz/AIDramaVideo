"""异地/多卡 8GB GPU 算力节点管理 REST API。"""

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import GPUWorkerNode
from app.queue.cluster_pool import cluster_pool
from app.security import validate_service_url

router = APIRouter(prefix="/api/nodes", tags=["Distributed GPU Cluster"])


class GPUWorkerNodeCreate(BaseModel):
  """注册异地/局域网 RTX 5070 8GB 算力节点请求体。"""

  name: str = Field(..., min_length=1, max_length=100)
  base_url: str = Field(..., description="Tailscale IP (如 http://100.64.0.11:8188) 或 HTTPS 隧道")
  api_token: str = Field(default="", max_length=256)
  gpu_tier: str = Field(default="RTX_5070_8G", max_length=64)
  priority: int = Field(default=10, ge=1, le=999, description="数值越小越优先，本机兜底为 100")
  enabled: bool = Field(default=True)

  @field_validator("base_url")
  @classmethod
  def _check_url(cls, v: str) -> str:
    return validate_service_url(v)


class GPUWorkerNodeUpdate(BaseModel):
  """更新算力节点配置（开关/优先级/地址）。"""

  name: Optional[str] = None
  base_url: Optional[str] = None
  api_token: Optional[str] = None
  gpu_tier: Optional[str] = None
  priority: Optional[int] = Field(default=None, ge=1, le=999)
  enabled: Optional[bool] = None

  @field_validator("base_url")
  @classmethod
  def _check_url(cls, v: Optional[str]) -> Optional[str]:
    return validate_service_url(v) if v is not None else None


class GPUWorkerNodeOut(BaseModel):
  """算力节点响应模型（隐藏敏感 api_token 明文，仅返回 has_token）。"""

  model_config = ConfigDict(from_attributes=True)

  id: str
  name: str
  base_url: str
  gpu_tier: str
  priority: int
  is_local: bool
  enabled: bool
  status: str
  last_vram_free_mb: float
  last_error: str
  last_checked_at: Optional[datetime]


@router.get("", response_model=List[GPUWorkerNodeOut], summary="查询所有算力节点")
def list_nodes(db: Session = Depends(get_db)) -> List[GPUWorkerNode]:
  from app.config import settings

  cluster_pool.ensure_local_node()
  stmt = select(GPUWorkerNode).order_by(
      GPUWorkerNode.priority.asc(), GPUWorkerNode.created_at.asc()
  )
  if settings.remote_only_mode:
    stmt = stmt.where(GPUWorkerNode.is_local.is_(False))
  return list(db.execute(stmt).scalars().all())


@router.post(
    "",
    response_model=GPUWorkerNodeOut,
    status_code=status.HTTP_201_CREATED,
    summary="新增异地 RTX 5070 8GB 算力节点",
)
def create_node(
    body: GPUWorkerNodeCreate, db: Session = Depends(get_db)
) -> GPUWorkerNode:
  node = GPUWorkerNode(**body.model_dump(), is_local=False)
  db.add(node)
  try:
    db.commit()
  except IntegrityError as exc:
    db.rollback()
    raise HTTPException(status_code=409, detail=f"节点名称 '{body.name}' 已存在") from exc
  db.refresh(node)
  return node


@router.patch("/{node_id}", response_model=GPUWorkerNodeOut, summary="更新或启用/禁用算力节点")
def update_node(
    node_id: str, body: GPUWorkerNodeUpdate, db: Session = Depends(get_db)
) -> GPUWorkerNode:
  node = db.get(GPUWorkerNode, node_id)
  if not node:
    raise HTTPException(status_code=404, detail="算力节点不存在")
  for field, value in body.model_dump(exclude_unset=True).items():
    setattr(node, field, value)
  db.commit()
  db.refresh(node)
  return node


@router.delete("/{node_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除异地算力节点")
def delete_node(node_id: str, db: Session = Depends(get_db)) -> None:
  node = db.get(GPUWorkerNode, node_id)
  if not node:
    raise HTTPException(status_code=404, detail="算力节点不存在")
  if node.is_local:
    raise HTTPException(status_code=400, detail="本机 4060 兜底节点不允许删除，可禁用或修改地址")
  db.delete(node)
  db.commit()


@router.post("/probe-all", summary="立即并发探测全部节点在线状态与实时空闲显存")
async def probe_all_nodes() -> dict:
  results = await cluster_pool.refresh_all_health()
  online_count = sum(1 for r in results if r["online"])
  return {"total": len(results), "online": online_count, "nodes": results}
