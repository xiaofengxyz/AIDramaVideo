"""通用多风格双通道图像生成服务（本地 ComfyUI 8GB 商用生图 + OmniRoute image-gen）。

职责：
1. 支持双通道自由切换（`auto` | `comfyui` | `omniroute`）：
   - 本地 ComfyUI 通道：自动探测 `models/checkpoints` 商用生图权重（SDXL-Turbo / Juggernaut / Animagine 等），
     执行前后自动调用 `/free` 释放 8GB 显存，免费无限量出 9:16 竖屏高清图；
   - OmniRoute 通道：调用 OpenAI 兼容 `/v1/images/generations`（兼容 `b64_json` 与 `url` 返回），
     适合高精度锁脸定妆照与关键帧首图生成；
2. 100% 跨题材通用（按项目 `genre` 动态匹配画风锁），零单剧硬编码。
"""

import base64
import json
import logging
from pathlib import Path
import random
from typing import Any, Dict, Optional

import httpx

from app.agents.skill_loader import resolve_style_profile
from app.config import settings
from app.renderers.comfyui_client import ComfyUIClient

logger = logging.getLogger(__name__)


class ImageGenService:
  """通用双通道图像生成适配器（远程/多节点 ComfyUI 节点池 + OmniRoute）。"""

  def __init__(self, client: Optional[ComfyUIClient] = None) -> None:
    # 若显式传入 client（如单测或指定节点），直接使用；否则按需通过 cluster_pool 动态调度。
    self._injected_client = client
    self.client = client or ComfyUIClient()

  @property
  def _config_path(self) -> Path:
    return settings.data_dir / ".image_gen_config.json"

  def get_config(self, *, mask_key: bool = True) -> Dict[str, Any]:
    """读取生图通道配置（默认对 API Key 脱敏）。"""
    cfg: Dict[str, Any] = {
        "provider": "auto",
        "omniroute_base_url": "",
        "omniroute_api_key": "",
        "omniroute_image_model": "image-gen",
    }
    if self._config_path.exists():
      try:
        saved = json.loads(self._config_path.read_text(encoding="utf-8"))
        if isinstance(saved, dict):
          cfg.update(saved)
      except Exception:
        pass
    if mask_key:
      raw_key = str(cfg.get("omniroute_api_key") or "")
      cfg["has_api_key"] = bool(raw_key)
      cfg["omniroute_api_key"] = (
          f"{raw_key[:4]}****{raw_key[-4:]}" if len(raw_key) > 8 else ("****" if raw_key else "")
      )
    return cfg

  def save_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
    """持久化更新生图通道配置（若未传新 Key 则保留原有 Key）。"""
    current = self.get_config(mask_key=False)
    for key in ("provider", "omniroute_base_url", "omniroute_image_model"):
      if key in updates and updates[key] is not None:
        current[key] = str(updates[key]).strip()
    if updates.get("omniroute_api_key") and "****" not in str(updates["omniroute_api_key"]):
      current["omniroute_api_key"] = str(updates["omniroute_api_key"]).strip()
    if current["provider"] not in ("auto", "comfyui", "omniroute"):
      current["provider"] = "auto"
    self._config_path.parent.mkdir(parents=True, exist_ok=True)
    self._config_path.write_text(
        json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return self.get_config(mask_key=True)

  async def _detect_first_checkpoint(
      self, client: Optional[ComfyUIClient] = None
  ) -> Optional[str]:
    """查询指定 ComfyUI 节点已安装的第一个可用生图 Checkpoint 名称。"""
    target_client = client or self.client
    try:
      async with target_client._client(10.0) as http_client:
        resp = await http_client.get(
            f"{target_client.base_url}/object_info/CheckpointLoaderSimple"
        )
        if resp.status_code != 200:
          return None
        info = resp.json()
        ckpts = (
            info.get("CheckpointLoaderSimple", {})
            .get("input", {})
            .get("required", {})
            .get("ckpt_name", [[]])[0]
        )
        if isinstance(ckpts, list) and ckpts:
          return str(ckpts[0])
    except Exception as exc:
      logger.warning(
          "探测 ComfyUI (%s) 生图权重失败: %s", target_client.base_url, exc
      )
    return None

  async def _download_first_image(
      self,
      history_entry: Dict[str, Any],
      target_path: Path,
      client: Optional[ComfyUIClient] = None,
  ) -> Path:
    """从 ComfyUI history 中下载第一张生成的图片。"""
    target_client = client or self.client
    outputs = history_entry.get("outputs", {})
    for node_output in outputs.values():
      images = node_output.get("images") or []
      if images:
        info = images[0]
        params = {
            "filename": info["filename"],
            "subfolder": info.get("subfolder", ""),
            "type": info.get("type", "output"),
        }
        async with target_client._client(60.0) as http_client:
          resp = await http_client.get(
              f"{target_client.base_url}/view",
              params=params,
          )
          resp.raise_for_status()
          target_path.parent.mkdir(parents=True, exist_ok=True)
          target_path.write_bytes(resp.content)
          return target_path
    raise RuntimeError("ComfyUI 图像生成任务未返回任何图片输出。")

  async def _generate_via_omniroute(
      self,
      *,
      positive_prompt: str,
      output_rel_path: str,
      cfg: Dict[str, Any],
  ) -> Dict[str, Any]:
    """调用 OmniRoute OpenAI 兼容 `/images/generations` 接口生图并落盘。"""
    base_url = str(cfg.get("omniroute_base_url") or "").rstrip("/")
    api_key = str(cfg.get("omniroute_api_key") or "")
    model_name = str(cfg.get("omniroute_image_model") or "image-gen")
    if not base_url:
      raise RuntimeError("尚未配置 OmniRoute Base URL")

    endpoint = (
        f"{base_url}/images/generations"
        if base_url.endswith("/v1")
        else f"{base_url}/v1/images/generations"
    )
    headers = {"Content-Type": "application/json"}
    if api_key:
      headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model_name,
        "prompt": positive_prompt,
        "n": 1,
        "size": "1024x1792",
        "response_format": "b64_json",
    }
    async with httpx.AsyncClient(timeout=120.0) as http_client:
      resp = await http_client.post(endpoint, headers=headers, json=payload)
      resp.raise_for_status()
      data = resp.json()

    items = data.get("data") or []
    if not items:
      raise RuntimeError("OmniRoute 生图未返回 data 数组")

    first = items[0]
    target_abs = settings.data_dir / output_rel_path
    target_abs.parent.mkdir(parents=True, exist_ok=True)
    if first.get("b64_json"):
      target_abs.write_bytes(base64.b64decode(first["b64_json"]))
    elif first.get("url"):
      async with httpx.AsyncClient(timeout=60.0) as http_client:
        img_resp = await http_client.get(str(first["url"]))
        img_resp.raise_for_status()
        target_abs.write_bytes(img_resp.content)
    else:
      raise RuntimeError("OmniRoute 生图返回中缺少 b64_json 与 url")

    return {
        "status": "GENERATED",
        "provider": "omniroute",
        "model": model_name,
        "image_path": output_rel_path,
        "positive_prompt": positive_prompt,
        "message": f"已通过 OmniRoute ({model_name}) 生成高清 9:16 图像。",
    }

  def build_prompt(
      self,
      *,
      subject_prompt: str,
      genre: str = "",
      negative_prompt: str = "",
      kind: str = "portrait",
  ) -> tuple[str, str]:
    """按题材风格拼装通用正向/负向图像提示词。"""
    profile = resolve_style_profile(genre)
    clean_subject = (subject_prompt or "").strip()
    if kind == "keyframe":
      positive = (
          f"{profile.visual_style_lock} {clean_subject} "
          "9:16 vertical cinematic frame, sharp focus, expressive storytelling composition, "
          "no subtitles, no text, no watermark."
      )
    else:
      positive = f"{profile.portrait_style_prompt}, {clean_subject}".strip(", ")

    neg = (
        f"{profile.negative_style_prompt}, {negative_prompt}".strip(", ")
        if negative_prompt
        else profile.negative_style_prompt
    )
    return positive, neg

  async def _run_comfy_t2i_on_client(
      self,
      *,
      client: ComfyUIClient,
      ckpt: str,
      positive: str,
      negative: str,
      output_rel_path: str,
      kind: str,
      seed: Optional[int],
      node_label: str,
  ) -> Dict[str, Any]:
    """在指定的 ComfyUI 节点客户端上执行 9:16 文生图工作流并下载落盘。"""
    wf_path = settings.workflow_dir / "portrait_t2i_universal.json"
    wf = json.loads(wf_path.read_text(encoding="utf-8"))
    wf["4"]["inputs"]["ckpt_name"] = ckpt
    wf["6"]["inputs"]["text"] = positive
    wf["7"]["inputs"]["text"] = negative
    wf["3"]["inputs"]["seed"] = (
        seed if seed is not None else random.randint(1, 2**31 - 1)
    )
    wf["9"]["inputs"]["filename_prefix"] = f"{kind}_{Path(output_rel_path).stem}"

    await client.free_vram()
    history = await client.queue_prompt_and_wait(wf)
    target_abs = settings.data_dir / output_rel_path
    await self._download_first_image(history, target_abs, client=client)
    await client.free_vram()

    return {
        "status": "GENERATED",
        "provider": "comfyui",
        "node_name": node_label,
        "image_path": output_rel_path,
        "checkpoint": ckpt,
        "positive_prompt": positive,
        "negative_prompt": negative,
        "message": f"已通过节点「{node_label}」使用权重 {ckpt} 生成高清 9:16 图像。",
    }

  async def generate_image(
      self,
      *,
      subject_prompt: str,
      output_rel_path: str,
      genre: str = "",
      negative_prompt: str = "",
      kind: str = "portrait",
      checkpoint_name: Optional[str] = None,
      seed: Optional[int] = None,
      provider_override: Optional[str] = None,
  ) -> Dict[str, Any]:
    """执行双通道图像生成（优先通过 cluster_pool 调度远程 ComfyUI，支持回退 OmniRoute）。"""
    positive, negative = self.build_prompt(
        subject_prompt=subject_prompt,
        genre=genre,
        negative_prompt=negative_prompt,
        kind=kind,
    )
    cfg = self.get_config(mask_key=False)
    selected_provider = (provider_override or cfg.get("provider") or "auto").lower()

    # 若显式指定 omniroute，直接走 OmniRoute image-gen
    if selected_provider == "omniroute":
      return await self._generate_via_omniroute(
          positive_prompt=positive,
          output_rel_path=output_rel_path,
          cfg=cfg,
      )

    # 场景 1：显式注入了客户端（如单测场景）
    if self._injected_client is not None:
      ckpt = checkpoint_name or await self._detect_first_checkpoint(
          self._injected_client
      )
      if ckpt:
        return await self._run_comfy_t2i_on_client(
            client=self._injected_client,
            ckpt=ckpt,
            positive=positive,
            negative=negative,
            output_rel_path=output_rel_path,
            kind=kind,
            seed=seed,
            node_label=self._injected_client.base_url,
        )
    else:
      # 场景 2：通过 cluster_pool 按优先级挑选在线 ComfyUI 节点（支持多台远程节点级联故障转移）
      from app.queue.cluster_pool import cluster_pool

      tried_node_ids: set[str] = set()
      while True:
        selected = await cluster_pool.pick_available_comfy_node(
            exclude_node_ids=tried_node_ids, require_idle=True
        )
        if selected is None:
          selected = await cluster_pool.pick_available_comfy_node(
              exclude_node_ids=tried_node_ids, require_idle=False
          )
        if selected is None:
          break

        tried_node_ids.add(selected.id)
        try:
          node_client = ComfyUIClient(
              base_url=selected.base_url, api_token=selected.api_token
          )
        except ValueError as url_exc:
          cluster_pool.mark_node_degraded(selected.id, str(url_exc))
          continue

        ckpt = checkpoint_name or await self._detect_first_checkpoint(node_client)
        if not ckpt:
          logger.info(
              "节点 [%s] (%s) 未检测到生图 Checkpoint，尝试下一节点...",
              selected.name,
              selected.base_url,
          )
          continue

        async with cluster_pool.get_node_lock(selected.id):
          try:
            return await self._run_comfy_t2i_on_client(
                client=node_client,
                ckpt=ckpt,
                positive=positive,
                negative=negative,
                output_rel_path=output_rel_path,
                kind=kind,
                seed=seed,
                node_label=selected.name,
            )
          except Exception as run_exc:
            logger.warning(
                "节点 [%s] 文生图执行异常（%s），尝试下一节点...",
                selected.name,
                run_exc,
            )
            if not selected.is_local:
              cluster_pool.mark_node_degraded(selected.id, str(run_exc))
            continue

    # auto 模式下若所有 ComfyUI 节点无生图权重或不可用，且配置了 OmniRoute，则无缝自动走 OmniRoute
    if selected_provider == "auto" and cfg.get("omniroute_base_url"):
      return await self._generate_via_omniroute(
          positive_prompt=positive,
          output_rel_path=output_rel_path,
          cfg=cfg,
      )
    return {
        "status": "NEEDS_CHECKPOINT",
        "image_path": "",
        "positive_prompt": positive,
        "negative_prompt": negative,
        "message": (
            "所有在线 ComfyUI 算力节点暂未检测到生图 Checkpoint 权重（或节点离线），"
            "且未配置 OmniRoute 生图地址。请在远程节点放入 SDXL/Flux Checkpoint，"
            "或在「本地账号 & 模型网关」中填写 OmniRoute 生图配置。"
        ),
    }


image_gen_service = ImageGenService()
