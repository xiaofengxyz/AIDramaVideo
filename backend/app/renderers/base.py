"""统一视频渲染适配器抽象层与混合引擎路由（Hybrid Renderer Router）。

职责：
1. 定义 `ShotRenderContext`：在分镜进入渲染前，自动从全局 `ActorAsset` 与
   `ProjectActorCast` 注入人设提示词、换装覆写、参考图、LoRA、TTS 音色及 3D 模型路径。
2. 定义 `VideoRenderAdapter` 抽象接口，屏蔽底层 Blender / ComfyUI 差异。
3. 提供 `HybridRenderRouter`，按镜头引擎类型自动分发至：
   - 分支 A: Blender 4.5 无头引擎（直出 1080x1920，跳过超分）
   - 分支 B: ComfyUI 本地轻量化 AI 视频（480x832 -> 自动串联 Real-ESRGAN+RIFE 超分至 1080P）
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import json
from typing import Any, Awaitable, Callable, Dict, Optional

from app.models import Shot

ProgressCallback = Callable[[int, str], Awaitable[None]]


@dataclass
class ShotRenderContext:
  """单分镜完整渲染上下文（已融合全局演员资产与剧内换装覆写）。"""

  shot_id: str
  episode_id: str
  sequence_order: int
  revision: int
  render_engine: str
  is_golden_3s: bool
  dialogue_text: str
  action_prompt: str
  camera_preset: str
  max_duration_sec: float
  bvh_motion_path: str
  keyframe_image_path: str
  chain_from_prev: bool = False
  prev_shot_last_frame_path: str = ""

  # 自动注入的演员跨剧复用资产与年龄/服装造型变体信息
  actor_stage_name: str = ""
  role_name: str = ""
  age_stage: str = "默认"
  outfit_name: str = "常服"
  vfx_preset: str = "NONE"
  vfx_impact_time_sec: float = 0.0
  merged_positive_prompt: str = ""
  negative_prompt: str = ""
  actor_reference_image: str = ""
  extra_reference_images: list[str] = field(default_factory=list)
  outfit_reference_image: str = ""
  lora_path: str = ""
  lora_trigger_word: str = ""
  lora_weight: float = 0.8
  tts_provider: str = "cosyvoice2"
  tts_voice_id: str = ""
  model_3d_path: str = ""
  model_3d_format: str = "vrm"
  material_overrides: Dict[str, Any] = field(default_factory=dict)

  # 附加运行参数（例如单镜头重抽的自定义 Seed）
  seed: Optional[int] = None

  @classmethod
  def from_orm_shot(
      cls, shot: Shot, payload: Optional[Dict[str, Any]] = None
  ) -> "ShotRenderContext":
    """从 ORM Shot 对象构建渲染上下文，自动拼装全局演员资产与换装覆盖参数。"""
    payload = payload or {}
    actor = shot.cast.actor if shot.cast else None

    # 针对 MiniMax H3 采用三段式强隔离 Prompt，严防抢词、尾部即兴乱语及角色名/旁白串词
    if shot.render_engine == "COMFYUI_MINIMAX_H3":
      clean_action = (shot.action_prompt or "").strip()
      clean_dialogue = (shot.dialogue_text or "").strip()
      # 提取说话人的外貌特征（剔除角色名本身，避免 H3 把人名念出来）
      speaker_visual = ""
      if actor and actor.base_prompt:
        speaker_visual = actor.base_prompt.strip()
        for nm in (actor.stage_name, shot.cast.role_name if shot.cast else ""):
          if nm:
            speaker_visual = speaker_visual.replace(nm, "")
        speaker_visual = speaker_visual.strip("，,、 ")
      speaker_ref = (
          f"特征为「{speaker_visual[:40]}」的人物"
          if speaker_visual
          else "主镜头焦点人物"
      )
      if clean_dialogue:
        speech_block = (
            f"【对白与口型】仅由画面中{speaker_ref}用标准普通话（Standard Mandarin Chinese）"
            f"清晰说出唯一一句台词：“{clean_dialogue}”，口型与发音精准同步；"
            "画面中其余所有人物全程保持闭口。说完此句后所有人物立即闭口保持沉默至镜头结束，"
            "严禁即兴补充任何多余台词、方言或含糊乱语，严禁念出角色姓名、旁白或画面提示词。"
        )
      else:
        speech_block = (
            "【对白与口型】本镜无任何人物说话，所有人物全程保持闭口，仅保留真实环境音与动作拟音。"
        )
      project_genre = ""
      if getattr(shot, "episode", None) and getattr(shot.episode, "project", None):
        project_genre = shot.episode.project.genre or ""
      from app.agents.skill_loader import resolve_style_profile

      style_lock = resolve_style_profile(project_genre).visual_style_lock
      # 显式注入当前变体的年龄段与换装覆写，防止视频模型忽略换装只照抄底图衣服
      outfit_lock = ""
      if shot.cast and shot.cast.outfit_override_prompt:
        age_tag = (
            f"（{shot.cast.age_stage}阶段）"
            if getattr(shot.cast, "age_stage", "默认") not in ("", "默认")
            else ""
        )
        outfit_lock = (
            f"【造型锁定】主角{age_tag}必须严格穿着「{shot.cast.outfit_override_prompt.strip()}」，"
            "严禁擅自更换服装或年龄外貌。\n"
        )
      quality_block = (
          f"【画质与禁令】{style_lock}"
          "纯净画面，无任何字幕、无文字、无水印（no subtitles, no captions, no text on screen）。"
      )
      merged_prompt = f"{clean_action}\n{outfit_lock}{speech_block}\n{quality_block}"
    else:
      prompt_parts = []
      if actor and actor.lora_trigger_word:
        prompt_parts.append(actor.lora_trigger_word.strip())
      if actor and actor.base_prompt:
        prompt_parts.append(actor.base_prompt.strip())
      if shot.cast and shot.cast.outfit_override_prompt:
        prompt_parts.append(shot.cast.outfit_override_prompt.strip())
      if shot.action_prompt:
        prompt_parts.append(shot.action_prompt.strip())
      merged_prompt = ", ".join(p for p in prompt_parts if p)

    # 首帧参考图优先级：分镜首帧图 > 演员定妆照 > 演员正面三视图
    ref_image = (
        shot.keyframe_image_path
        or (actor.portrait_path if actor else "")
        or (actor.turnaround_front_path if actor else "")
    )

    try:
      mat_overrides = json.loads(
          (shot.cast.material_override_json if shot.cast else "{}") or "{}"
      )
    except json.JSONDecodeError:
      mat_overrides = {}

    return cls(
        shot_id=shot.id,
        episode_id=shot.episode_id,
        sequence_order=shot.sequence_order,
        revision=shot.revision,
        render_engine=shot.render_engine,
        is_golden_3s=shot.is_golden_3s,
        chain_from_prev=bool(getattr(shot, "chain_from_prev", False)),
        dialogue_text=shot.dialogue_text,
        action_prompt=shot.action_prompt,
        camera_preset=shot.camera_preset,
        max_duration_sec=shot.max_duration_sec,
        bvh_motion_path=shot.bvh_motion_path,
        keyframe_image_path=shot.keyframe_image_path,
        actor_stage_name=actor.stage_name if actor else "",
        role_name=shot.cast.role_name if shot.cast else "",
        age_stage=(
            getattr(shot.cast, "age_stage", "默认") if shot.cast else "默认"
        ),
        outfit_name=(
            getattr(shot.cast, "outfit_name", "常服") if shot.cast else "常服"
        ),
        vfx_preset=getattr(shot, "vfx_preset", "NONE") or "NONE",
        vfx_impact_time_sec=float(
            getattr(shot, "vfx_impact_time_sec", 0.0) or 0.0
        ),
        merged_positive_prompt=merged_prompt,
        negative_prompt=actor.negative_prompt if actor else "",
        actor_reference_image=ref_image,
        outfit_reference_image=(
            shot.cast.outfit_ref_image_path if shot.cast else ""
        ),
        lora_path=actor.lora_path if actor else "",
        lora_trigger_word=actor.lora_trigger_word if actor else "",
        lora_weight=actor.lora_weight if actor else 0.8,
        tts_provider=actor.tts_provider if actor else "cosyvoice2",
        tts_voice_id=(
            (getattr(shot.cast, "voice_override_id", "") if shot.cast else "")
            or (actor.tts_voice_id if actor else "")
        ),
        model_3d_path=actor.model_3d_path if actor else "",
        model_3d_format=actor.model_3d_format if actor else "vrm",
        material_overrides=mat_overrides,
        seed=payload.get("seed"),
    )


@dataclass
class RenderResult:
  """单分镜渲染结果对象。"""

  raw_video_path: str
  final_1080p_path: str
  skipped_upscale: bool
  engine_used: str
  metadata: Dict[str, Any] = field(default_factory=dict)


class VideoRenderAdapter(ABC):
  """视频渲染引擎统一抽象基类。"""

  @abstractmethod
  async def render(
      self,
      ctx: ShotRenderContext,
      progress_callback: Optional[ProgressCallback] = None,
  ) -> RenderResult:
    """执行分镜视频渲染，最终必须交付 1080x1920 30fps 成片片段。"""


class HybridRenderRouter:
  """混合渲染引擎路由器。"""

  @staticmethod
  def get_adapter(render_engine: str) -> VideoRenderAdapter:
    """根据引擎标识返回对应适配器实例。"""
    from app.renderers.blender_adapter import BlenderHeadlessAdapter
    from app.renderers.comfyui_adapter import ComfyUIVideoAdapter

    if render_engine == "BLENDER_EEVEE":
      return BlenderHeadlessAdapter()
    if render_engine in (
        "COMFYUI_WAN_I2V",
        "COMFYUI_MINIMAX_H3",
        "COMFYUI_LIVEPORTRAIT",
    ):
      return ComfyUIVideoAdapter()
    raise ValueError(f"未知的渲染引擎类型: {render_engine}")
