"""异地/多台 8GB GPU 算力节点池调度器（支持自动故障转移与本机 4060 兜底）。

核心设计原则：
1. 零单点故障：服务启动时自动确保存在本机兜底节点（`local-4060`，`http://127.0.0.1:8188`，
   `priority=100`）。当异地两台 RTX 5070（`priority=10`）任意一台或全部离线/断网时，
   3 秒快速探测跳过并静默回退至本机 4060，绝不卡死队列。
2. 单卡绝对防爆：每个 GPU 节点维护独立的 `asyncio.Lock`（Concurrency=1），
   并在每次分配任务前与完成后调用该节点的 `/free` 释放 8GB 显存。
3. 异常冷却机制：异地节点若因网络抖动失败，自动进入 60 秒冷却期，避免连续重试浪费时间。
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import time
from typing import Dict, List, Optional

from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal
from app.models import GPUWorkerNode
from app.queue.event_bus import event_bus
from app.renderers.comfyui_client import ComfyUIClient

logger = logging.getLogger(__name__)


@dataclass
class SelectedNode:
  """已选中并准备执行的 GPU 节点快照。"""

  id: str
  name: str
  base_url: str
  api_token: str
  gpu_tier: str
  is_local: bool


class GPUClusterPool:
  """多台 8GB GPU 节点（本地 4060 + 异地 5070）弹性算力池。"""

  def __init__(self) -> None:
    self._node_locks: Dict[str, asyncio.Lock] = {}
    self._cooldown_until: Dict[str, float] = {}

  def ensure_local_node(self) -> None:
    """确保数据库中始终存在本机 RTX 4060 8GB 兜底节点。"""
    with SessionLocal() as db:
      existing = db.execute(
          select(GPUWorkerNode).where(GPUWorkerNode.is_local.is_(True))
      ).scalar_one_or_none()
      if not existing:
        db.add(
            GPUWorkerNode(
                name="本机 RTX 4060 8GB (默认兜底)",
                base_url=settings.comfyui_base_url,
                gpu_tier="RTX_4060_8G",
                priority=100,
                is_local=True,
                enabled=True,
                status="UNKNOWN",
            )
        )
        db.commit()

  def get_node_lock(self, node_id: str) -> asyncio.Lock:
    """返回指定 GPU 节点的单卡串行互斥锁（每张 8GB 显卡严格 Concurrency=1）。"""
    if node_id not in self._node_locks:
      self._node_locks[node_id] = asyncio.Lock()
    return self._node_locks[node_id]

  def mark_node_degraded(self, node_id: str, reason: str, cooldown_sec: float = 60.0) -> None:
    """将断网或异常的异地节点置入冷却期并更新状态。"""
    self._cooldown_until[node_id] = time.monotonic() + cooldown_sec
    with SessionLocal() as db:
      node = db.get(GPUWorkerNode, node_id)
      if node:
        node.status = "OFFLINE"
        node.last_error = reason[:500]
        node.last_checked_at = datetime.now(timezone.utc)
        db.commit()

  async def refresh_all_health(self) -> List[Dict[str, object]]:
    """并行探测所有已注册节点的在线状态与实时空闲显存。"""
    self.ensure_local_node()
    with SessionLocal() as db:
      nodes = list(
          db.execute(
              select(GPUWorkerNode).order_by(
                  GPUWorkerNode.priority.asc(), GPUWorkerNode.created_at.asc()
              )
          )
          .scalars()
          .all()
      )
      snapshots = [
          (n.id, n.name, n.base_url, n.api_token, n.enabled, n.is_local, n.priority, n.gpu_tier)
          for n in nodes
      ]

    async def _probe(item):
      nid, name, base_url, token, enabled, is_local, priority, tier = item
      if not enabled:
        return {
            "id": nid,
            "name": name,
            "base_url": base_url,
            "online": False,
            "status": "DISABLED",
            "vram_free_mb": 0.0,
            "is_local": is_local,
            "priority": priority,
            "gpu_tier": tier,
            "error": "已手动禁用",
        }
      client = ComfyUIClient(base_url=base_url, api_token=token)
      health = await client.check_health(timeout_sec=3.0)
      now = datetime.now(timezone.utc)
      with SessionLocal() as db:
        node = db.get(GPUWorkerNode, nid)
        if node:
          node.status = "ONLINE" if health.get("online") else "OFFLINE"
          node.last_vram_free_mb = float(health.get("vram_free_mb") or 0.0)
          node.last_error = "" if health.get("online") else str(health.get("error") or "")[:500]
          node.last_checked_at = now
          db.commit()
      return {
          "id": nid,
          "name": name,
          "base_url": base_url,
          "online": bool(health.get("online")),
          "status": "ONLINE" if health.get("online") else "OFFLINE",
          "vram_free_mb": float(health.get("vram_free_mb") or 0.0),
          "gpu_name": health.get("gpu_name", ""),
          "is_local": is_local,
          "priority": priority,
          "gpu_tier": tier,
          "error": health.get("error", ""),
      }

    results = await asyncio.gather(*(_probe(s) for s in snapshots))
    await event_bus.publish("cluster_health", {"nodes": results})
    return list(results)

  async def pick_available_comfy_node(
      self,
      *,
      exclude_node_ids: Optional[set[str]] = None,
      require_idle: bool = True,
  ) -> Optional[SelectedNode]:
    """按「全部远程节点优先 -> 最后才回退本机」顺序挑选可用 ComfyUI 节点。

    调度规则：
    1. 严格按 `is_local ASC, priority ASC` 排序：只要还有任意一台远程节点在线且空闲，
       绝对优先分配远程节点，不会因为某一台远程节点故障就直接跳回本机；
    2. `exclude_node_ids` 排除本次任务已失败的节点，实现 5070-A -> 5070-B -> 本机 4060 的级联故障转移；
    3. 每张卡通过 `get_node_lock(id)` 严格保证单卡 Concurrency=1 防爆 8GB 显存，
       多台在线卡之间完全并行执行（有一台用一台，有几台用几台）。
    """
    self.ensure_local_node()
    excluded = exclude_node_ids or set()
    now_mono = time.monotonic()

    with SessionLocal() as db:
      candidates = list(
          db.execute(
              select(GPUWorkerNode)
              .where(GPUWorkerNode.enabled.is_(True))
              .order_by(
                  GPUWorkerNode.is_local.asc(),  # 远程节点永远排在本机节点之前
                  GPUWorkerNode.priority.asc(),
                  GPUWorkerNode.created_at.asc(),
              )
          )
          .scalars()
          .all()
      )
      snapshots = [
          SelectedNode(
              id=n.id,
              name=n.name,
              base_url=n.base_url,
              api_token=n.api_token,
              gpu_tier=n.gpu_tier,
              is_local=n.is_local,
          )
          for n in candidates
          if n.id not in excluded
      ]

    local_fallback: Optional[SelectedNode] = None
    for cand in snapshots:
      if cand.is_local:
        local_fallback = cand
      if not cand.is_local and self._cooldown_until.get(cand.id, 0.0) > now_mono:
        logger.info("异地节点 [%s] 处于冷却期，继续尝试下一远程节点。", cand.name)
        continue

      lock = self.get_node_lock(cand.id)
      if require_idle and lock.locked():
        continue

      client = ComfyUIClient(base_url=cand.base_url, api_token=cand.api_token)
      health = await client.check_health(timeout_sec=3.0)
      with SessionLocal() as db:
        node = db.get(GPUWorkerNode, cand.id)
        if node:
          node.status = "ONLINE" if health.get("online") else "OFFLINE"
          node.last_vram_free_mb = float(health.get("vram_free_mb") or 0.0)
          node.last_error = "" if health.get("online") else str(health.get("error") or "")[:500]
          node.last_checked_at = datetime.now(timezone.utc)
          db.commit()

      if health.get("online"):
        logger.info(
            "算力池调度命中节点: [%s] (远程=%s, %s, 空闲显存 %.0f MB)",
            cand.name,
            not cand.is_local,
            cand.base_url,
            float(health.get("vram_free_mb") or 0.0),
        )
        return cand

      if not cand.is_local:
        logger.warning(
            "异地节点 [%s] (%s) 离线，继续顺延探测下一远程节点...",
            cand.name,
            cand.base_url,
        )
        self._cooldown_until[cand.id] = now_mono + 60.0

    # 仅当所有可用远程节点均离线/忙碌时，若本机未排除且空闲则回退本机
    if local_fallback and (not require_idle or not self.get_node_lock(local_fallback.id).locked()):
      logger.warning(
          "所有远程算力节点当前均不可用，最后回退至本机节点 [%s]。", local_fallback.name
      )
      return local_fallback

    return None

  def count_enabled_nodes(self) -> int:
    """返回当前已启用的 GPU 节点总数，用于控制最大并行派发协程数。"""
    self.ensure_local_node()
    with SessionLocal() as db:
      rows = db.execute(
          select(GPUWorkerNode.id).where(GPUWorkerNode.enabled.is_(True))
      ).all()
      return max(1, len(rows))


cluster_pool = GPUClusterPool()
