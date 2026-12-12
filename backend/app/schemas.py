"""Pydantic v2 数据校验与序列化 Schema 定义。"""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from app.security import get_license_risk_warning, validate_commercial_license

RenderEngineType = Literal[
    "BLENDER_EEVEE",
    "COMFYUI_WAN_I2V",
    "COMFYUI_MINIMAX_H3",
    "COMFYUI_LIVEPORTRAIT",
]

VfxPresetType = Literal[
    "NONE",
    "IMPACT_LIGHT",
    "IMPACT_HEAVY",
    "ULTIMATE_FLASH",
    "SPEED_SLASH",
]

TtsProviderType = Literal[
    "cosyvoice2",
    "fish_speech",
    "kokoro",
    "custom_commercial",
]


class ActorAssetBase(BaseModel):
  """全局演员资产基础字段。"""

  stage_name: str = Field(..., min_length=1, max_length=100, description="艺名")
  gender: str = Field(default="unknown", max_length=20)
  age_range: str = Field(default="", max_length=32)
  base_prompt: str = Field(default="", description="基础人设正向提示词")
  negative_prompt: str = Field(default="", description="基础人设负向提示词")
  portrait_path: str = Field(default="", max_length=512)
  turnaround_front_path: str = Field(default="", max_length=512)
  turnaround_side_path: str = Field(default="", max_length=512)
  turnaround_back_path: str = Field(default="", max_length=512)
  expression_sheet_path: str = Field(default="", max_length=512)
  lora_path: str = Field(default="", max_length=512)
  lora_trigger_word: str = Field(default="", max_length=255)
  lora_weight: float = Field(default=0.8, ge=0.0, le=2.0)
  tts_provider: TtsProviderType = Field(default="cosyvoice2")
  tts_voice_id: str = Field(default="", max_length=128)
  model_3d_path: str = Field(default="", max_length=512)
  model_3d_format: Literal["vrm", "fbx", "glb"] = Field(default="vrm")
  license_type: str = Field(default="COMMERCIAL_OWNED", max_length=64)
  commercial_license_note: str = Field(default="")

  @field_validator("license_type")
  @classmethod
  def _check_license(cls, value: str) -> str:
    return validate_commercial_license(value)


class ActorAssetCreate(ActorAssetBase):
  """创建全局演员请求体。"""


class ActorAssetUpdate(BaseModel):
  """更新全局演员请求体（全字段可选）。"""

  stage_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
  gender: Optional[str] = None
  age_range: Optional[str] = None
  base_prompt: Optional[str] = None
  negative_prompt: Optional[str] = None
  portrait_path: Optional[str] = None
  turnaround_front_path: Optional[str] = None
  turnaround_side_path: Optional[str] = None
  turnaround_back_path: Optional[str] = None
  expression_sheet_path: Optional[str] = None
  lora_path: Optional[str] = None
  lora_trigger_word: Optional[str] = None
  lora_weight: Optional[float] = Field(default=None, ge=0.0, le=2.0)
  tts_provider: Optional[TtsProviderType] = None
  tts_voice_id: Optional[str] = None
  model_3d_path: Optional[str] = None
  model_3d_format: Optional[Literal["vrm", "fbx", "glb"]] = None
  license_type: Optional[str] = None
  commercial_license_note: Optional[str] = None

  @field_validator("license_type")
  @classmethod
  def _check_license(cls, value: Optional[str]) -> Optional[str]:
    if value is None:
      return None
    return validate_commercial_license(value)


class ActorAssetOut(ActorAssetBase):
  """全局演员响应模型（附带非阻塞式版权风险软提醒）。"""

  model_config = ConfigDict(from_attributes=True)

  id: str
  created_at: datetime
  updated_at: datetime

  @computed_field
  @property
  def license_warning(self) -> str:
    """当许可协议含非商业限制时返回软提醒文案，不阻止使用。"""
    return get_license_risk_warning(self.license_type)


class ActorBundleExport(BaseModel):
  """可导入/导出的全局演员资产包结构。"""

  schema_version: str = "1.0"
  exported_at: datetime
  actors: List[ActorAssetBase]


class ProjectCreate(BaseModel):
  """创建短剧项目请求体。"""

  title: str = Field(..., min_length=1, max_length=200)
  genre: str = Field(default="都市逆袭", max_length=64)
  enable_ai_watermark: bool = Field(default=True)
  watermark_text: str = Field(default="内容由 AI 辅助生成", max_length=128)


class ProjectOut(BaseModel):
  """短剧项目响应模型。"""

  model_config = ConfigDict(from_attributes=True)

  id: str
  title: str
  genre: str
  aspect_ratio: str
  target_width: int
  target_height: int
  target_fps: int
  enable_ai_watermark: bool
  watermark_text: str
  created_at: datetime


class ProjectCharacterCreate(BaseModel):
  """创建剧内逻辑角色（贯通多年龄段与多服装造型的主身份）。"""

  canonical_name: str = Field(..., min_length=1, max_length=100)
  bio: str = Field(default="")
  is_lead: bool = Field(default=False)


class ProjectCharacterOut(BaseModel):
  """剧内逻辑角色响应模型（含旗下所有年龄/服装变体）。"""

  model_config = ConfigDict(from_attributes=True)

  id: str
  project_id: str
  canonical_name: str
  bio: str
  is_lead: bool
  created_at: datetime
  variants: List["ProjectActorCastOut"] = Field(default_factory=list)


class ProjectActorCastCreate(BaseModel):
  """将全局演员绑定到具体短剧的特定年龄段/服装造型变体。"""

  actor_id: str
  role_name: str = Field(..., min_length=1, max_length=100)
  character_id: Optional[str] = None
  age_stage: str = Field(default="默认", max_length=32)
  outfit_name: str = Field(default="常服", max_length=64)
  voice_override_id: str = Field(default="", max_length=128)
  is_default_variant: bool = Field(default=True)
  role_description: str = Field(default="")
  outfit_override_prompt: str = Field(default="")
  outfit_ref_image_path: str = Field(default="")
  hair_ref_image_path: str = Field(default="")
  material_override_json: str = Field(default="{}")
  is_lead: bool = Field(default=False)


class ProjectActorCastUpdate(BaseModel):
  """局部更新角色年龄段/服装造型变体（含更换演员、换装、覆写音色）。"""

  actor_id: Optional[str] = None
  age_stage: Optional[str] = Field(default=None, max_length=32)
  outfit_name: Optional[str] = Field(default=None, max_length=64)
  voice_override_id: Optional[str] = Field(default=None, max_length=128)
  is_default_variant: Optional[bool] = None
  role_description: Optional[str] = None
  outfit_override_prompt: Optional[str] = None
  outfit_ref_image_path: Optional[str] = None
  hair_ref_image_path: Optional[str] = None
  material_override_json: Optional[str] = None
  is_lead: Optional[bool] = None


class ProjectActorCastOut(BaseModel):
  """项目选角造型变体响应模型（附带关联的全局演员详情）。"""

  model_config = ConfigDict(from_attributes=True)

  id: str
  project_id: str
  character_id: Optional[str] = None
  actor_id: str
  role_name: str
  age_stage: str = "默认"
  outfit_name: str = "常服"
  voice_override_id: str = ""
  is_default_variant: bool = True
  role_description: str
  outfit_override_prompt: str
  outfit_ref_image_path: str
  hair_ref_image_path: str
  material_override_json: str
  is_lead: bool
  created_at: datetime
  actor: Optional[ActorAssetOut] = None


class EpisodeCreate(BaseModel):
  """创建分集请求体。"""

  episode_number: int = Field(..., ge=1)
  title: str = Field(..., min_length=1, max_length=200)
  bgm_path: str = Field(default="")


class EpisodeOut(BaseModel):
  """分集响应模型。"""

  model_config = ConfigDict(from_attributes=True)

  id: str
  project_id: str
  episode_number: int
  title: str
  bgm_path: str
  final_video_path: str
  status: str
  created_at: datetime


class ShotCreate(BaseModel):
  """创建分镜请求体。"""

  sequence_order: int = Field(..., ge=1)
  cast_id: Optional[str] = None
  secondary_cast_ids_json: str = Field(default="[]")
  render_engine: RenderEngineType = Field(default="BLENDER_EEVEE")
  vfx_preset: VfxPresetType = Field(default="NONE")
  vfx_impact_time_sec: float = Field(default=0.0, ge=0.0, le=6.0)
  is_golden_3s: bool = Field(default=False)
  chain_from_prev: bool = Field(default=False)
  dialogue_text: str = Field(default="")
  action_prompt: str = Field(default="")
  bvh_motion_path: str = Field(default="")
  camera_preset: str = Field(default="MEDIUM_PUSH_IN")
  max_duration_sec: float = Field(default=2.8, ge=1.0, le=6.0)
  keyframe_image_path: str = Field(default="")
  audio_tts_path: str = Field(default="")
  sfx_path: str = Field(default="")


class ShotUpdate(BaseModel):
  """更新分镜配置（如切换演员变体、同框对手、切换渲染引擎、配置打斗特效预设）。"""

  cast_id: Optional[str] = None
  secondary_cast_ids_json: Optional[str] = None
  render_engine: Optional[RenderEngineType] = None
  vfx_preset: Optional[VfxPresetType] = None
  vfx_impact_time_sec: Optional[float] = Field(default=None, ge=0.0, le=6.0)
  is_golden_3s: Optional[bool] = None
  chain_from_prev: Optional[bool] = None
  dialogue_text: Optional[str] = None
  action_prompt: Optional[str] = None
  bvh_motion_path: Optional[str] = None
  camera_preset: Optional[str] = None
  max_duration_sec: Optional[float] = Field(default=None, ge=1.0, le=6.0)
  keyframe_image_path: Optional[str] = None
  audio_tts_path: Optional[str] = None
  sfx_path: Optional[str] = None


class ShotOut(BaseModel):
  """分镜响应模型（包含自动注入的演员上下文摘要与特效预设）。"""

  model_config = ConfigDict(from_attributes=True)

  id: str
  episode_id: str
  sequence_order: int
  cast_id: Optional[str]
  secondary_cast_ids_json: str = "[]"
  render_engine: str
  vfx_preset: str = "NONE"
  vfx_impact_time_sec: float = 0.0
  is_golden_3s: bool
  chain_from_prev: bool = False
  dialogue_text: str
  action_prompt: str
  bvh_motion_path: str
  camera_preset: str
  max_duration_sec: float
  keyframe_image_path: str
  raw_video_path: str
  upscaled_video_path: str
  audio_tts_path: str
  sfx_path: str
  revision: int
  status: str
  cast: Optional[ProjectActorCastOut] = None


class RenderTaskOut(BaseModel):
  """串行队列任务响应模型。"""

  model_config = ConfigDict(from_attributes=True)

  id: str
  shot_id: Optional[str]
  episode_id: Optional[str]
  task_type: str
  priority: int
  status: str
  progress: int
  error_message: str
  retry_count: int
  payload_json: str
  created_at: datetime
  started_at: Optional[datetime]
  finished_at: Optional[datetime]


class RerollShotRequest(BaseModel):
  """单镜头局部重抽请求体。"""

  render_engine: Optional[RenderEngineType] = None
  seed: Optional[int] = None
  override_prompt: Optional[str] = None
  auto_recompose_episode: bool = Field(
      default=False,
      description="重抽完成后是否自动重新合成整集成片",
  )


class ComposeEpisodeRequest(BaseModel):
  """整集商业化合成参数。"""

  enable_ai_watermark: Optional[bool] = None
  watermark_text: Optional[str] = None
  trim_silence_frames: bool = Field(default=True)
  enable_audio_ducking: bool = Field(default=True)
  extra_options: Dict[str, Any] = Field(default_factory=dict)
