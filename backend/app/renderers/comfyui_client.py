"""ComfyUI 本地 HTTP API 客户端（融合 OpenMontage 断线恢复与报错提炼精华）。

核心能力：
1. `check_health()`：查询 ComfyUI `/system_stats`，实时返回在线状态与 RTX 4060 显存占用。
2. `free_vram()`：调用 `POST /free` 强制卸载模型与清理显存，防 8GB 单卡 OOM。
3. `compact_execution_error()`（借鉴 OpenMontage `tools/_comfyui/client.py`）：
   从冗长的 ComfyUI `status.messages` 中提取精准的一行节点级错误原因。
4. `queue_prompt_and_wait(..., resume_prompt_id=...)`（借鉴 OpenMontage 断线续传）：
   支持传入已有 `prompt_id` 续查 `/history/{prompt_id}`，避免超时或重启后重复烧卡。
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional
import uuid

import httpx

from app.config import settings
from app.security import validate_service_url

logger = logging.getLogger(__name__)


class ComfyUIExecutionError(RuntimeError):
  """携带 `prompt_id` 的 ComfyUI 执行异常，便于上层断点恢复。"""

  def __init__(self, message: str, prompt_id: Optional[str] = None) -> None:
    super().__init__(message)
    self.prompt_id = prompt_id


def compact_execution_error(messages: Any, limit: int = 800) -> str:
  """从 ComfyUI `status.messages` 提炼一行可读的节点报错摘要。"""
  if isinstance(messages, list):
    for item in messages:
      if not (isinstance(item, (list, tuple)) and len(item) >= 2):
        continue
      kind, payload = item[0], item[1]
      if kind == "execution_error" and isinstance(payload, dict):
        node = payload.get("node_type") or payload.get("node_id") or "UnknownNode"
        exc = payload.get("exception_type") or "Error"
        raw_msg = str(payload.get("exception_message") or "").strip().splitlines()
        first_line = raw_msg[0] if raw_msg else ""
        return f"[{node}] {exc}: {first_line}"[:limit]
  text = json.dumps(messages, ensure_ascii=False, default=str)
  return text[:limit]


class ComfyUIClient:
  """适配本地或异地 ComfyUI（含秋叶整合包、Tailscale / HTTPS 隧道）的异步客户端。"""

  def __init__(
      self,
      base_url: Optional[str] = None,
      api_token: str = "",
  ) -> None:
    self.base_url = validate_service_url(base_url or settings.comfyui_base_url)
    self.api_token = (api_token or "").strip()
    self.client_id = f"drama_studio_{uuid.uuid4().hex[:8]}"

  def _auth_headers(self) -> Dict[str, str]:
    """构造远程 ComfyUI 网关所需的 Bearer Token 鉴权请求头。"""
    return (
        {"Authorization": f"Bearer {self.api_token}"} if self.api_token else {}
    )

  def _client(self, timeout: float) -> httpx.AsyncClient:
    """创建绕过系统代理并附带可选 Bearer Token 的异步客户端。"""
    return httpx.AsyncClient(
        timeout=timeout, trust_env=False, headers=self._auth_headers()
    )

  async def check_health(self, timeout_sec: float = 3.5) -> Dict[str, Any]:
    """探测 ComfyUI 是否在线并返回 GPU 显存实时水位。"""
    try:
      async with self._client(timeout_sec) as client:
        resp = await client.get(f"{self.base_url}/system_stats")
        resp.raise_for_status()
        stats = resp.json()
        devices = stats.get("devices") or []
        gpu = devices[0] if devices else {}
        return {
            "online": True,
            "base_url": self.base_url,
            "gpu_name": gpu.get("name", "unknown"),
            "vram_total_mb": round(gpu.get("vram_total", 0) / (1024 * 1024), 1),
            "vram_free_mb": round(gpu.get("vram_free", 0) / (1024 * 1024), 1),
        }
    except httpx.HTTPError as exc:
      return {"online": False, "base_url": self.base_url, "error": str(exc)}

  async def free_vram(self) -> bool:
    """调用 ComfyUI `/free` 接口强制卸载模型与清理显存缓存。"""
    try:
      async with self._client(10.0) as client:
        resp = await client.post(
            f"{self.base_url}/free",
            json={"unload_models": True, "free_memory": True},
        )
        ok = resp.status_code == 200
        logger.info("VRAM Guard -> ComfyUI /free 状态: %s", resp.status_code)
        return ok
    except httpx.HTTPError as exc:
      logger.warning("ComfyUI /free 调用跳过（本地服务未就绪）: %s", exc)
      return False

  async def upload_image(self, local_image_path: Path) -> str:
    """将本地参考图上传至 ComfyUI，返回服务端文件名。"""
    if not local_image_path.exists():
      raise FileNotFoundError(f"参考图不存在: {local_image_path}")
    async with self._client(60.0) as client:
      with local_image_path.open("rb") as fh:
        files = {"image": (local_image_path.name, fh, "application/octet-stream")}
        data = {"overwrite": "true"}
        resp = await client.post(
            f"{self.base_url}/upload/image", files=files, data=data
        )
        resp.raise_for_status()
        return str(resp.json()["name"])

  async def queue_prompt_and_wait(
      self,
      workflow: Dict[str, Any],
      *,
      poll_interval_sec: float = 2.0,
      resume_prompt_id: Optional[str] = None,
  ) -> Dict[str, Any]:
    """提交工作流或按 `resume_prompt_id` 断线续查，直到生成完成。"""
    prompt_id = resume_prompt_id
    if not prompt_id:
      async with self._client(30.0) as client:
        resp = await client.post(
            f"{self.base_url}/prompt",
            json={"prompt": workflow, "client_id": self.client_id},
        )
        if resp.status_code >= 400:
          raise ComfyUIExecutionError(
              f"ComfyUI 工作流提交失败 ({resp.status_code}): {resp.text[:500]}"
          )
        prompt_id = str(resp.json()["prompt_id"])

    elapsed = 0.0
    # 轮询历史记录必须同样使用 self._client()，确保携带 Bearer Token 且绕过系统代理。
    async with self._client(30.0) as client:
      while elapsed < settings.comfyui_timeout_sec:
        hist_resp = await client.get(f"{self.base_url}/history/{prompt_id}")
        if hist_resp.status_code == 200:
          history = hist_resp.json()
          if prompt_id in history:
            entry = history[prompt_id]
            status_obj = entry.get("status") or {}
            if status_obj.get("status_str") == "error":
              summary = compact_execution_error(status_obj.get("messages"))
              raise ComfyUIExecutionError(
                  f"ComfyUI 执行报错: {summary}", prompt_id=prompt_id
              )
            entry["_prompt_id"] = prompt_id
            return entry
        await asyncio.sleep(poll_interval_sec)
        elapsed += poll_interval_sec

    raise ComfyUIExecutionError(
        f"ComfyUI 执行超时 ({settings.comfyui_timeout_sec}s)，可凭 prompt_id={prompt_id} 断线恢复",
        prompt_id=prompt_id,
    )

  async def download_first_video(
      self, history_record: Dict[str, Any], target_path: Path
  ) -> Path:
    """从 ComfyUI 历史记录中提取首个视频输出并下载至目标路径。"""
    outputs = history_record.get("outputs", {})
    video_meta = None
    for node_output in outputs.values():
      for key in ("gifs", "videos", "images"):
        items = node_output.get(key) or []
        for item in items:
          fname = item.get("filename", "")
          if fname.lower().endswith((".mp4", ".webm", ".mov")):
            video_meta = item
            break
        if video_meta:
          break
      if video_meta:
        break

    if not video_meta:
      raise ComfyUIExecutionError(
          f"ComfyUI 工作流未返回视频文件输出: {json.dumps(outputs, ensure_ascii=False)[:400]}",
          prompt_id=history_record.get("_prompt_id"),
      )

    params = {
        "filename": video_meta["filename"],
        "subfolder": video_meta.get("subfolder", ""),
        "type": video_meta.get("type", "output"),
    }
    target_path.parent.mkdir(parents=True, exist_ok=True)
    async with self._client(120.0) as client:
      resp = await client.get(f"{self.base_url}/view", params=params)
      resp.raise_for_status()
      target_path.write_bytes(resp.content)
    return target_path
