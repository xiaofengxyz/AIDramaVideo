"""分支 A：Blender 4.5 后台无头渲染适配器（常规文戏 / 对话 / 过场镜头）。

核心特性：
1. 以 `blender -b [template.blend] --disable-autoexec -P driver_script.py -- config.json`
   安全无头模式运行（严禁 shell=True，杜绝命令注入与恶意内嵌脚本）。
2. 自动传递全局演员库 3D 模型路径、动作库 (.bvh)、剧内材质覆盖及运镜预设。
3. 强制启用 Eevee Next 引擎原生直出 1080x1920 30fps MP4，自动跳过 AI 超分节点。
"""

import asyncio
import json
import logging
from pathlib import Path
import subprocess
from typing import List, Optional

from app.config import settings
from app.renderers.base import (
    ProgressCallback,
    RenderResult,
    ShotRenderContext,
    VideoRenderAdapter,
)
from app.security import resolve_safe_path

logger = logging.getLogger(__name__)


class BlenderHeadlessAdapter(VideoRenderAdapter):
  """Blender 无头渲染引擎适配器（分支 A，约占整集 70% 镜头）。"""

  def build_command(
      self,
      config_json_path: Path,
      template_blend: Optional[str] = None,
  ) -> List[str]:
    """构建安全的 Blender 无头执行命令参数列表。

    Args:
      config_json_path: 传递给驱动脚本的临时配置 JSON 路径。
      template_blend: 可选的场景模板 `.blend` 路径。

    Returns:
      可直接传给 `subprocess.run(..., shell=False)` 的参数列表。
    """
    driver_script = (settings.blender_script_dir / "driver_script.py").resolve()
    cmd = [settings.blender_executable, "--background"]
    if template_blend and Path(template_blend).exists():
      cmd.append(str(Path(template_blend).resolve()))
    # 安全审计要求：禁用 .blend 模板内的自动执行脚本，仅运行受控白名单驱动脚本
    cmd.extend([
        "--disable-autoexec",
        "--python",
        str(driver_script),
        "--",
        str(config_json_path.resolve()),
    ])
    return cmd

  async def render(
      self,
      ctx: ShotRenderContext,
      progress_callback: Optional[ProgressCallback] = None,
  ) -> RenderResult:
    """调用 Blender 后台无头模式渲染 1080x1920 30fps 分镜视频。"""
    if progress_callback:
      await progress_callback(20, "分支 A：正在准备 Blender 4.5 Eevee 无头场景...")

    out_dir = settings.output_dir / "shots" / ctx.episode_id
    out_dir.mkdir(parents=True, exist_ok=True)
    output_mp4 = out_dir / f"shot_{ctx.sequence_order:03d}_rev{ctx.revision}_blender_1080p.mp4"

    # 解析演员 3D 模型与动作文件安全路径
    resolved_3d = ""
    if ctx.model_3d_path:
      resolved_3d = str(resolve_safe_path(ctx.model_3d_path))
    resolved_bvh = ""
    if ctx.bvh_motion_path:
      resolved_bvh = str(resolve_safe_path(ctx.bvh_motion_path))

    driver_config = {
        "shot_id": ctx.shot_id,
        "output_path": str(output_mp4.resolve()),
        "render_mode": "VIDEO",
        "width": settings.target_width,
        "height": settings.target_height,
        "fps": settings.target_fps,
        "duration_sec": ctx.max_duration_sec,
        "model_3d_path": resolved_3d,
        "model_3d_format": ctx.model_3d_format,
        "bvh_motion_path": resolved_bvh,
        "camera_preset": ctx.camera_preset,
        "vfx_preset": ctx.vfx_preset,
        "vfx_impact_time_sec": ctx.vfx_impact_time_sec,
        "material_overrides": ctx.material_overrides,
        "use_toon_shader": True,
        "dialogue_text": ctx.dialogue_text,
    }

    config_path = (
        settings.temp_dir / f"blender_cfg_{ctx.shot_id}_rev{ctx.revision}.json"
    )
    config_path.write_text(
        json.dumps(driver_config, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    cmd = self.build_command(
        config_json_path=config_path,
        template_blend=settings.blender_default_template or None,
    )

    if progress_callback:
      await progress_callback(
          45, "分支 A：Blender Eevee Next 正在直出 1080x1920 竖屏镜头..."
      )

    logger.info("执行 Blender 无头渲染命令: %s", " ".join(cmd))
    completed = await asyncio.to_thread(
        subprocess.run,
        cmd,
        shell=False,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )

    if completed.returncode != 0 or not output_mp4.exists():
      err_tail = (completed.stderr or completed.stdout or "")[-1200:]
      raise RuntimeError(
          f"Blender 无头渲染失败 (exit={completed.returncode}): {err_tail}"
      )

    if progress_callback:
      await progress_callback(
          92, "分支 A 渲染完成（原生 1080P，已自动跳过 AI 超分节点）"
      )

    rel_out = output_mp4.relative_to(settings.data_dir).as_posix()
    return RenderResult(
        raw_video_path=rel_out,
        final_1080p_path=rel_out,
        skipped_upscale=True,
        engine_used="BLENDER_EEVEE",
        metadata={"resolution": "1080x1920", "fps": settings.target_fps},
    )

  async def render_vfx_keyframe(self, ctx: ShotRenderContext) -> str:
    """无头渲染单帧 3D 动作 + 剑气/冲击波首帧 PNG，供 MiniMax-H3 FL2VA 图生视频锁定构图。"""
    out_dir = settings.asset_dir / "keyframes" / ctx.episode_id
    out_dir.mkdir(parents=True, exist_ok=True)
    output_png = out_dir / f"shot_{ctx.sequence_order:03d}_rev{ctx.revision}_vfx_3d.png"

    resolved_3d = (
        str(resolve_safe_path(ctx.model_3d_path)) if ctx.model_3d_path else ""
    )
    resolved_bvh = (
        str(resolve_safe_path(ctx.bvh_motion_path)) if ctx.bvh_motion_path else ""
    )

    driver_config = {
        "shot_id": ctx.shot_id,
        "output_path": str(output_png.resolve()),
        "render_mode": "KEYFRAME",
        "width": settings.comfy_low_res_width,
        "height": 864,
        "fps": settings.target_fps,
        "duration_sec": ctx.max_duration_sec,
        "model_3d_path": resolved_3d,
        "model_3d_format": ctx.model_3d_format,
        "bvh_motion_path": resolved_bvh,
        "camera_preset": ctx.camera_preset,
        "vfx_preset": ctx.vfx_preset or "IMPACT_HEAVY",
        "vfx_impact_time_sec": ctx.vfx_impact_time_sec,
        "material_overrides": ctx.material_overrides,
        "use_toon_shader": True,
        "dialogue_text": ctx.dialogue_text,
    }

    config_path = (
        settings.temp_dir / f"blender_kf_{ctx.shot_id}_rev{ctx.revision}.json"
    )
    config_path.write_text(
        json.dumps(driver_config, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    cmd = self.build_command(
        config_json_path=config_path,
        template_blend=settings.blender_default_template or None,
    )
    logger.info("执行 Blender 3D 特效首帧渲染命令: %s", " ".join(cmd))
    completed = await asyncio.to_thread(
        subprocess.run,
        cmd,
        shell=False,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    if completed.returncode != 0 or not output_png.exists():
      err_tail = (completed.stderr or completed.stdout or "")[-1200:]
      raise RuntimeError(
          f"Blender 3D 特效首帧渲染失败 (exit={completed.returncode}): {err_tail}"
      )
    return output_png.relative_to(settings.data_dir).as_posix()
