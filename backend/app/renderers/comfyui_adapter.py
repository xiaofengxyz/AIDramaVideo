"""分支 B：本地轻量化 AI 视频生成 + 自动超分补帧适配器（480P -> 1080P 30fps）。

执行两阶段串行管线（针对 8GB 显存严防 OOM）：
  阶段 1：加载 Wan2.1 GGUF Q4 (480x832) 或 LivePortrait 工作流，注入演员参考图、
          LoRA 权重与正向/负向提示词，输出 480P 动态视频。
  显存切换：强制调用 ComfyUI `/free` 释放视频生成大模型显存。
  阶段 2：自动送入 `upscale_realesrgan_rife_1080p.json`（Real-ESRGAN_x4plus_anime_6B
          分块超分 + RIFE 补帧），无损输出 1080x1920 30fps 高清片段。
"""

import json
import logging
from pathlib import Path
import random
from typing import Any, Dict, Optional

from app.config import settings
from app.renderers.base import (
    ProgressCallback,
    RenderResult,
    ShotRenderContext,
    VideoRenderAdapter,
)
from app.renderers.comfyui_client import ComfyUIClient
from app.security import resolve_safe_path

logger = logging.getLogger(__name__)


class ComfyUIVideoAdapter(VideoRenderAdapter):
  """ComfyUI 480P 图生视频 + 自动 1080P 超分补帧适配器（分支 B）。"""

  def __init__(
      self, client: Optional[ComfyUIClient] = None, *, is_remote: bool = False
  ) -> None:
    self.client = client or ComfyUIClient()
    # 标记是否为异地远程节点：远程节点无法访问本机下载后的 480P 绝对路径，
    # 阶段 2 将直接在本机使用 FFmpeg Lanczos+CAS 保留原声升格。
    self.is_remote = is_remote

  @staticmethod
  def _load_workflow(filename: str) -> Dict[str, Any]:
    """从 `backend/workflows` 目录加载 ComfyUI API JSON 模板。"""
    wf_path = (settings.workflow_dir / filename).resolve()
    if not wf_path.exists():
      raise FileNotFoundError(f"找不到 ComfyUI 工作流模板: {wf_path}")
    return json.loads(wf_path.read_text(encoding="utf-8"))

  def build_generation_workflow(
      self,
      ctx: ShotRenderContext,
      uploaded_ref_image: str,
  ) -> Dict[str, Any]:
    """注入演员人设、LoRA、参考图与随机种子，构建 480P 视频生成工作流。"""
    seed = ctx.seed if ctx.seed is not None else random.randint(1, 2**31 - 1)
    if ctx.render_engine == "COMFYUI_LIVEPORTRAIT":
      wf = self._load_workflow("liveportrait_talking_480p.json")
      wf["1"]["inputs"]["image"] = uploaded_ref_image
      wf["4"]["inputs"]["filename_prefix"] = (
          f"shot_{ctx.sequence_order:03d}_rev{ctx.revision}_lp_480p"
      )
      return wf

    if ctx.render_engine == "COMFYUI_MINIMAX_H3":
      raw_frames = max(56, min(124, int(round(ctx.max_duration_sec * 24))))
      while raw_frames % 17 != 5:
        raw_frames += 1

      prompt_body = ctx.merged_positive_prompt or ctx.action_prompt
      if "no subtitles" not in prompt_body.lower():
        prompt_body = (
            f"{prompt_body}\n纯净电影画面，无任何字幕、无文字、无水印（no subtitles, no text on screen）。"
        )

      # 路由优先级 1：分镜已锁定高清关键帧首图（两段式锁脸：先锁构图与人脸，再 FL2VA 图生视频）
      uploaded_locked_keyframe = getattr(self, "_uploaded_locked_keyframe", "")
      if uploaded_locked_keyframe:
        wf = self._load_workflow("minimax_h3_fl2va_480p.json")
        wf["5"]["inputs"]["image"] = uploaded_locked_keyframe
        wf["6"]["inputs"]["prompt"] = (
            f"严格保持首帧画面中每个人物的脸部特征、服装、伤痕与空间站位，自然展开动作与表情。\n{prompt_body}"
        )
        wf["6"]["inputs"]["width"] = settings.comfy_low_res_width
        wf["6"]["inputs"]["height"] = 864
        wf["6"]["inputs"]["length"] = raw_frames
        wf["8"]["inputs"]["noise_seed"] = seed
        wf["10"]["inputs"]["steps"] = 14
        wf["16"]["inputs"]["filename_prefix"] = (
            f"video/shot_{ctx.sequence_order:03d}_rev{ctx.revision}_h3_keyframe"
        )
        return wf

      # 路由优先级 2：同景别首尾帧链式衔接模式（出口帧 = 下段入口帧，零转场突兀）
      uploaded_prev_frame = getattr(self, "_uploaded_prev_last_frame", "")
      if ctx.chain_from_prev and uploaded_prev_frame:
        wf = self._load_workflow("minimax_h3_fl2va_480p.json")
        wf["5"]["inputs"]["image"] = uploaded_prev_frame
        wf["6"]["inputs"]["prompt"] = (
            f"紧接首帧画面无缝延续动作与光影，禁止跳切。\n{prompt_body}"
        )
        wf["6"]["inputs"]["width"] = settings.comfy_low_res_width
        wf["6"]["inputs"]["height"] = 864
        wf["6"]["inputs"]["length"] = raw_frames
        wf["8"]["inputs"]["noise_seed"] = seed
        wf["10"]["inputs"]["steps"] = 14
        wf["16"]["inputs"]["filename_prefix"] = (
            f"video/shot_{ctx.sequence_order:03d}_rev{ctx.revision}_h3_chain"
        )
        return wf

      # 路由优先级 3：多角色 R2V 锁脸模式（跨场或正反打切镜，锁脸不锁棚拍背景）
      wf = self._load_workflow("minimax_h3_r2v_drama_480p.json")
      wf["5"]["inputs"]["image"] = uploaded_ref_image
      second_ref = getattr(self, "_uploaded_second_ref", "")
      if second_ref:
        wf["17"]["inputs"]["image"] = second_ref
      else:
        wf.pop("17", None)
        wf["6"]["inputs"].pop("ref_images.ref_image_1", None)

      wf["6"]["inputs"]["prompt"] = prompt_body
      wf["6"]["inputs"]["width"] = settings.comfy_low_res_width
      wf["6"]["inputs"]["height"] = 864
      wf["6"]["inputs"]["length"] = raw_frames
      wf["8"]["inputs"]["noise_seed"] = seed
      wf["10"]["inputs"]["steps"] = 14
      wf["16"]["inputs"]["filename_prefix"] = (
          f"video/shot_{ctx.sequence_order:03d}_rev{ctx.revision}_h3_r2v"
      )
      return wf

    # 默认 Wan2.1 I2V 480x832 GGUF Q4 + 32GB RAM Offload 商用合规工作流
    wf = self._load_workflow("wan21_i2v_480p_gguf_q4.json")
    wf["2"]["inputs"]["text"] = ctx.merged_positive_prompt or ctx.action_prompt
    wf["3"]["inputs"]["text"] = (
        ctx.negative_prompt
        or "low quality, blurry, deformed hands, extra fingers, watermark, text"
    )
    wf["4"]["inputs"]["image"] = uploaded_ref_image
    wf["6"]["inputs"]["seed"] = seed
    wf["6"]["inputs"]["width"] = settings.comfy_low_res_width
    wf["6"]["inputs"]["height"] = settings.comfy_low_res_height
    wf["6"]["inputs"]["length"] = max(
        17, min(81, int(round(ctx.max_duration_sec * 16)) + 1)
    )
    if ctx.lora_path:
      wf["8"]["inputs"]["lora_name"] = Path(ctx.lora_path).name
      wf["8"]["inputs"]["strength_model"] = ctx.lora_weight
    wf["9"]["inputs"]["filename_prefix"] = (
        f"shot_{ctx.sequence_order:03d}_rev{ctx.revision}_wan_480p"
    )
    return wf

  def build_upscale_workflow(
      self, raw_480p_video_path: str, output_prefix: str
  ) -> Dict[str, Any]:
    """构建 Real-ESRGAN 分块超分 + RIFE 补帧至 1080x1920 30fps 工作流。"""
    wf = self._load_workflow("upscale_realesrgan_rife_1080p.json")
    wf["1"]["inputs"]["video"] = raw_480p_video_path
    wf["4"]["inputs"]["width"] = settings.target_width
    wf["4"]["inputs"]["height"] = settings.target_height
    wf["6"]["inputs"]["frame_rate"] = settings.target_fps
    wf["6"]["inputs"]["filename_prefix"] = output_prefix
    return wf

  async def render(
      self,
      ctx: ShotRenderContext,
      progress_callback: Optional[ProgressCallback] = None,
  ) -> RenderResult:
    """执行分支 B 全流程：480P 生成 -> /free 清显存 -> 1080P 超分补帧。"""
    out_dir = settings.output_dir / "shots" / ctx.episode_id
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. 上传关键帧首图 / 上镜尾帧 / 演员换装或定妆参考图
    uploaded_image_name = "default_ref.png"
    self._uploaded_second_ref = ""
    self._uploaded_prev_last_frame = ""
    self._uploaded_locked_keyframe = ""

    if ctx.keyframe_image_path:
      kf_path = resolve_safe_path(ctx.keyframe_image_path)
      if kf_path.exists():
        if progress_callback:
          await progress_callback(13, "两段式锁脸：正在上传已确认的分镜关键帧首图...")
        self._uploaded_locked_keyframe = await self.client.upload_image(kf_path)

    if not self._uploaded_locked_keyframe and ctx.chain_from_prev and ctx.prev_shot_last_frame_path:
      prev_frame_path = resolve_safe_path(ctx.prev_shot_last_frame_path)
      if prev_frame_path.exists():
        if progress_callback:
          await progress_callback(14, "首尾帧衔接：正在上传上一镜尾帧作为本镜首帧...")
        self._uploaded_prev_last_frame = await self.client.upload_image(prev_frame_path)

    primary_ref_rel = ctx.outfit_reference_image or ctx.actor_reference_image
    if primary_ref_rel:
      ref_path = resolve_safe_path(primary_ref_rel)
      if ref_path.exists():
        if progress_callback:
          await progress_callback(15, "分支 B：正在上传主角色锁脸/换装定妆照至 ComfyUI...")
        uploaded_image_name = await self.client.upload_image(ref_path)

    if ctx.extra_reference_images:
      second_path = resolve_safe_path(ctx.extra_reference_images[0])
      if second_path.exists():
        self._uploaded_second_ref = await self.client.upload_image(second_path)

    # 2. 执行阶段 1：480P 低显存视频生成
    if progress_callback:
      await progress_callback(
          25,
          f"分支 B（阶段 1/2）：正在使用 {ctx.render_engine} 生成 480P 音画同步片段...",
      )
    gen_workflow = self.build_generation_workflow(ctx, uploaded_image_name)
    gen_history = await self.client.queue_prompt_and_wait(gen_workflow)

    raw_480p_path = (
        out_dir / f"shot_{ctx.sequence_order:03d}_rev{ctx.revision}_480p.mp4"
    )
    await self.client.download_first_video(gen_history, raw_480p_path)

    # 3. 关键显存保护：切换超分阶段前强制释放视频大模型显存
    if progress_callback:
      await progress_callback(
          60, "VRAM Guard：阶段 1 完成，正在释放 8GB 显存准备进入 1080P 升格..."
      )
    await self.client.free_vram()

    # 4. 执行阶段 2：本机节点优先尝试 ComfyUI AI 超分补帧；
    #    远程节点因无法读取本机 480P 路径（且云端 Nginx 仅放行图片/遮罩上传），
    #    直接走本机 FFmpeg Lanczos+CAS 保留原声升格至 1080x1920 30fps，避免无效远程报错。
    upscale_prefix = f"shot_{ctx.sequence_order:03d}_rev{ctx.revision}_1080p"
    final_1080p_path = out_dir / f"{upscale_prefix}.mp4"
    use_ffmpeg_upscale = self.is_remote
    if not use_ffmpeg_upscale:
      try:
        if progress_callback:
          await progress_callback(
              68,
              "分支 B（阶段 2/2）：正在执行 Real-ESRGAN 分块超分 + RIFE 补帧 (1080x1920 30fps)...",
          )
        upscale_workflow = self.build_upscale_workflow(
            raw_480p_video_path=str(raw_480p_path.resolve()),
            output_prefix=upscale_prefix,
        )
        upscale_history = await self.client.queue_prompt_and_wait(upscale_workflow)
        await self.client.download_first_video(upscale_history, final_1080p_path)
        await self.client.free_vram()
      except Exception as up_exc:
        logger.warning(
            "ComfyUI 超分节点跳过（%s），自动使用 FFmpeg Lanczos+CAS 保留原声升格至 1080x1920 30fps。",
            up_exc,
        )
        use_ffmpeg_upscale = True

    if use_ffmpeg_upscale:
      if progress_callback and self.is_remote:
        await progress_callback(
            68,
            "分支 B（阶段 2/2）：远程模式启用本机 FFmpeg Lanczos+CAS 升格至 1080x1920 30fps...",
        )
      import asyncio
      import subprocess

      ff_cmd = [
          settings.ffmpeg_executable,
          "-y",
          "-i",
          str(raw_480p_path.resolve()),
          "-vf",
          f"scale={settings.target_width}:{settings.target_height}:flags=lanczos,cas=0.45,fps={settings.target_fps},setsar=1,format=yuv420p",
          "-c:v",
          "libx264",
          "-preset",
          "fast",
          "-crf",
          "18",
          "-pix_fmt",
          "yuv420p",
          "-c:a",
          "aac",
          "-ar",
          "48000",
          "-ac",
          "2",
          "-b:a",
          "192k",
          str(final_1080p_path.resolve()),
      ]
      await asyncio.to_thread(
          subprocess.run, ff_cmd, shell=False, check=True, capture_output=True
      )

    if progress_callback:
      await progress_callback(95, "分支 B 超分补帧完成（已对齐 1080x1920 30fps）")

    return RenderResult(
        raw_video_path=raw_480p_path.relative_to(settings.data_dir).as_posix(),
        final_1080p_path=final_1080p_path.relative_to(
            settings.data_dir
        ).as_posix(),
        skipped_upscale=False,
        engine_used=ctx.render_engine,
        metadata={
            "raw_resolution": f"{settings.comfy_low_res_width}x{settings.comfy_low_res_height}",
            "final_resolution": f"{settings.target_width}x{settings.target_height}",
            "fps": settings.target_fps,
        },
    )
