"""核心 ORM 数据模型定义。

包含六大核心实体：
1. ActorAsset: 全局跨剧演员资产表（数字艺人矩阵）
2. Project: 短剧项目表
3. ProjectActorCast: 剧目选角与换装/改名覆写映射表
4. Episode: 分集表
5. Shot: 分镜表（支持混合路由、黄金前3秒、单镜头独立重抽版本控制）
6. RenderTask: 单卡串行 FIFO 任务队列持久化表
"""

from datetime import datetime, timezone
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _generate_uuid() -> str:
  """生成标准 UUID4 字符串主键。"""
  return str(uuid.uuid4())


def _utc_now() -> datetime:
  """返回带时区信息的当前 UTC 时间。"""
  return datetime.now(timezone.utc)


class ActorAsset(Base):
  """全局跨剧演员资产表（Global Actor Asset Registry）。"""

  __tablename__ = "actor_assets"

  id: Mapped[str] = mapped_column(
      String(36), primary_key=True, default=_generate_uuid
  )
  stage_name: Mapped[str] = mapped_column(
      String(100), nullable=False, unique=True, index=True
  )
  gender: Mapped[str] = mapped_column(String(20), default="unknown")
  age_range: Mapped[str] = mapped_column(String(32), default="")
  base_prompt: Mapped[str] = mapped_column(Text, default="")
  negative_prompt: Mapped[str] = mapped_column(Text, default="")

  # 视觉定妆与多视角参考图路径
  portrait_path: Mapped[str] = mapped_column(String(512), default="")
  turnaround_front_path: Mapped[str] = mapped_column(String(512), default="")
  turnaround_side_path: Mapped[str] = mapped_column(String(512), default="")
  turnaround_back_path: Mapped[str] = mapped_column(String(512), default="")
  expression_sheet_path: Mapped[str] = mapped_column(String(512), default="")

  # LoRA 与专属商用音色绑定
  lora_path: Mapped[str] = mapped_column(String(512), default="")
  lora_trigger_word: Mapped[str] = mapped_column(String(255), default="")
  lora_weight: Mapped[float] = mapped_column(Float, default=0.8)
  tts_provider: Mapped[str] = mapped_column(String(50), default="cosyvoice2")
  tts_voice_id: Mapped[str] = mapped_column(String(128), default="")

  # Blender 3D 绑定模型资产
  model_3d_path: Mapped[str] = mapped_column(String(512), default="")
  model_3d_format: Mapped[str] = mapped_column(String(16), default="vrm")

  # 商用版权合规追踪
  license_type: Mapped[str] = mapped_column(
      String(64), default="COMMERCIAL_OWNED"
  )
  commercial_license_note: Mapped[str] = mapped_column(Text, default="")

  created_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now
  )
  updated_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
  )

  casts: Mapped[list["ProjectActorCast"]] = relationship(
      "ProjectActorCast", back_populates="actor"
  )


class Project(Base):
  """商业短剧项目表。"""

  __tablename__ = "projects"

  id: Mapped[str] = mapped_column(
      String(36), primary_key=True, default=_generate_uuid
  )
  title: Mapped[str] = mapped_column(String(200), nullable=False)
  genre: Mapped[str] = mapped_column(String(64), default="都市逆袭")
  aspect_ratio: Mapped[str] = mapped_column(String(16), default="9:16")
  target_width: Mapped[int] = mapped_column(Integer, default=1080)
  target_height: Mapped[int] = mapped_column(Integer, default=1920)
  target_fps: Mapped[int] = mapped_column(Integer, default=30)
  enable_ai_watermark: Mapped[bool] = mapped_column(Boolean, default=True)
  watermark_text: Mapped[str] = mapped_column(
      String(128), default="内容由 AI 辅助生成"
  )
  continuity_ledger_json: Mapped[str] = mapped_column(Text, default="{}")
  created_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now
  )
  updated_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
  )

  characters: Mapped[list["ProjectCharacter"]] = relationship(
      "ProjectCharacter",
      back_populates="project",
      cascade="all, delete-orphan",
  )
  casts: Mapped[list["ProjectActorCast"]] = relationship(
      "ProjectActorCast",
      back_populates="project",
      cascade="all, delete-orphan",
  )
  episodes: Mapped[list["Episode"]] = relationship(
      "Episode",
      back_populates="project",
      cascade="all, delete-orphan",
  )


class ProjectCharacter(Base):
  """剧内逻辑角色主表（贯通全剧跨年龄段与多套服装的身份锚点）。"""

  __tablename__ = "project_characters"
  __table_args__ = (
      UniqueConstraint(
          "project_id", "canonical_name", name="uq_project_canonical_name"
      ),
  )

  id: Mapped[str] = mapped_column(
      String(36), primary_key=True, default=_generate_uuid
  )
  project_id: Mapped[str] = mapped_column(
      String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
  )
  canonical_name: Mapped[str] = mapped_column(String(100), nullable=False)
  bio: Mapped[str] = mapped_column(Text, default="")
  is_lead: Mapped[bool] = mapped_column(Boolean, default=False)
  created_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now
  )

  project: Mapped["Project"] = relationship(
      "Project", back_populates="characters"
  )
  variants: Mapped[list["ProjectActorCast"]] = relationship(
      "ProjectActorCast",
      back_populates="character",
      cascade="all, delete-orphan",
  )


class ProjectActorCast(Base):
  """项目-演员造型变体映射表（支持同角色多年龄段换演员、多服装造型与材质覆写）。"""

  __tablename__ = "project_actor_casts"
  __table_args__ = (
      UniqueConstraint(
          "project_id",
          "role_name",
          "age_stage",
          "outfit_name",
          name="uq_project_role_stage_outfit",
      ),
  )

  id: Mapped[str] = mapped_column(
      String(36), primary_key=True, default=_generate_uuid
  )
  project_id: Mapped[str] = mapped_column(
      String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
  )
  character_id: Mapped[str | None] = mapped_column(
      String(36),
      ForeignKey("project_characters.id", ondelete="CASCADE"),
      nullable=True,
      index=True,
  )
  actor_id: Mapped[str] = mapped_column(
      String(36),
      ForeignKey("actor_assets.id", ondelete="RESTRICT"),
      nullable=False,
  )
  role_name: Mapped[str] = mapped_column(String(100), nullable=False)
  age_stage: Mapped[str] = mapped_column(String(32), default="默认")
  outfit_name: Mapped[str] = mapped_column(String(64), default="常服")
  voice_override_id: Mapped[str] = mapped_column(String(128), default="")
  is_default_variant: Mapped[bool] = mapped_column(Boolean, default=True)
  role_description: Mapped[str] = mapped_column(Text, default="")
  outfit_override_prompt: Mapped[str] = mapped_column(Text, default="")
  outfit_ref_image_path: Mapped[str] = mapped_column(String(512), default="")
  hair_ref_image_path: Mapped[str] = mapped_column(String(512), default="")
  material_override_json: Mapped[str] = mapped_column(Text, default="{}")
  is_lead: Mapped[bool] = mapped_column(Boolean, default=False)
  created_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now
  )

  project: Mapped["Project"] = relationship("Project", back_populates="casts")
  character: Mapped["ProjectCharacter | None"] = relationship(
      "ProjectCharacter", back_populates="variants"
  )
  actor: Mapped["ActorAsset"] = relationship(
      "ActorAsset", back_populates="casts"
  )
  shots: Mapped[list["Shot"]] = relationship("Shot", back_populates="cast")


class Episode(Base):
  """短剧分集表。"""

  __tablename__ = "episodes"
  __table_args__ = (
      UniqueConstraint(
          "project_id", "episode_number", name="uq_project_episode_number"
      ),
  )

  id: Mapped[str] = mapped_column(
      String(36), primary_key=True, default=_generate_uuid
  )
  project_id: Mapped[str] = mapped_column(
      String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
  )
  episode_number: Mapped[int] = mapped_column(Integer, nullable=False)
  title: Mapped[str] = mapped_column(String(200), nullable=False)
  bgm_path: Mapped[str] = mapped_column(String(512), default="")
  final_video_path: Mapped[str] = mapped_column(String(512), default="")
  status: Mapped[str] = mapped_column(String(32), default="DRAFT")
  created_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now
  )

  project: Mapped["Project"] = relationship(
      "Project", back_populates="episodes"
  )
  shots: Mapped[list["Shot"]] = relationship(
      "Shot",
      back_populates="episode",
      cascade="all, delete-orphan",
      order_by="Shot.sequence_order",
  )


class Shot(Base):
  """分镜表：控制混合渲染引擎路由、强节奏时长与单镜头局部重抽。"""

  __tablename__ = "shots"
  __table_args__ = (
      Index("idx_shots_episode_seq", "episode_id", "sequence_order"),
  )

  id: Mapped[str] = mapped_column(
      String(36), primary_key=True, default=_generate_uuid
  )
  episode_id: Mapped[str] = mapped_column(
      String(36), ForeignKey("episodes.id", ondelete="CASCADE"), nullable=False
  )
  sequence_order: Mapped[int] = mapped_column(Integer, nullable=False)
  cast_id: Mapped[str | None] = mapped_column(
      String(36),
      ForeignKey("project_actor_casts.id", ondelete="SET NULL"),
      nullable=True,
  )
  # 同框对手/配角变体 ID 列表（JSON 数组），用于双人打斗 R2V 精准锁脸不串年龄
  secondary_cast_ids_json: Mapped[str] = mapped_column(Text, default="[]")

  # 混合渲染引擎路由: BLENDER_EEVEE / COMFYUI_WAN_I2V / COMFYUI_MINIMAX_H3 / COMFYUI_LIVEPORTRAIT
  render_engine: Mapped[str] = mapped_column(
      String(32), default="BLENDER_EEVEE"
  )
  # 本地打斗与特技后期预设: NONE / IMPACT_LIGHT / IMPACT_HEAVY / ULTIMATE_FLASH / SPEED_SLASH
  vfx_preset: Mapped[str] = mapped_column(String(32), default="NONE")
  # 命中/爆发触发时刻（秒，0.0 表示自动取片段中后段 55% 处触发）
  vfx_impact_time_sec: Mapped[float] = mapped_column(Float, default=0.0)
  is_golden_3s: Mapped[bool] = mapped_column(Boolean, default=False)
  # 首尾帧链式衔接：True 时自动抽取上一镜最后一帧作为本镜首帧 (出口帧=下段入口帧)
  chain_from_prev: Mapped[bool] = mapped_column(Boolean, default=False)
  dialogue_text: Mapped[str] = mapped_column(Text, default="")
  action_prompt: Mapped[str] = mapped_column(Text, default="")
  bvh_motion_path: Mapped[str] = mapped_column(String(512), default="")
  camera_preset: Mapped[str] = mapped_column(
      String(64), default="MEDIUM_PUSH_IN"
  )
  max_duration_sec: Mapped[float] = mapped_column(Float, default=2.8)

  # 资产与阶段产物路径
  keyframe_image_path: Mapped[str] = mapped_column(String(512), default="")
  raw_video_path: Mapped[str] = mapped_column(String(512), default="")
  upscaled_video_path: Mapped[str] = mapped_column(String(512), default="")
  audio_tts_path: Mapped[str] = mapped_column(String(512), default="")
  sfx_path: Mapped[str] = mapped_column(String(512), default="")

  # 单镜头独立重抽版本号与状态
  revision: Mapped[int] = mapped_column(Integer, default=1)
  status: Mapped[str] = mapped_column(String(32), default="PENDING")
  created_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now
  )
  updated_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
  )

  episode: Mapped["Episode"] = relationship("Episode", back_populates="shots")
  cast: Mapped["ProjectActorCast | None"] = relationship(
      "ProjectActorCast", back_populates="shots"
  )
  tasks: Mapped[list["RenderTask"]] = relationship(
      "RenderTask", back_populates="shot", cascade="all, delete-orphan"
  )


class RenderTask(Base):
  """单卡串行 FIFO GPU 任务队列持久化表。"""

  __tablename__ = "render_tasks"
  __table_args__ = (
      Index("idx_render_tasks_queue", "status", "priority", "created_at"),
  )

  id: Mapped[str] = mapped_column(
      String(36), primary_key=True, default=_generate_uuid
  )
  shot_id: Mapped[str | None] = mapped_column(
      String(36), ForeignKey("shots.id", ondelete="CASCADE"), nullable=True
  )
  episode_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
  # 任务类型: RENDER_SHOT / UPSCALE_SHOT / COMPOSE_EPISODE
  task_type: Mapped[str] = mapped_column(String(32), nullable=False)
  priority: Mapped[int] = mapped_column(Integer, default=100)
  status: Mapped[str] = mapped_column(String(32), default="QUEUED")
  progress: Mapped[int] = mapped_column(Integer, default=0)
  error_message: Mapped[str] = mapped_column(Text, default="")
  retry_count: Mapped[int] = mapped_column(Integer, default=0)
  payload_json: Mapped[str] = mapped_column(Text, default="{}")
  created_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now
  )
  started_at: Mapped[datetime | None] = mapped_column(
      DateTime(timezone=True), nullable=True
  )
  finished_at: Mapped[datetime | None] = mapped_column(
      DateTime(timezone=True), nullable=True
  )

  shot: Mapped["Shot | None"] = relationship("Shot", back_populates="tasks")


class GPUWorkerNode(Base):
  """异地/多卡 8GB GPU 算力节点配置表。

  支持本机 4060 8GB（默认兜底）+ 异地 RTX 5070 8GB（Tailscale / HTTPS 隧道）。
  每张卡独立维持单卡串行锁 + `/free` 显存保护，异地节点离线时自动静默回退本机。
  """

  __tablename__ = "gpu_worker_nodes"

  id: Mapped[str] = mapped_column(
      String(36), primary_key=True, default=_generate_uuid
  )
  name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
  base_url: Mapped[str] = mapped_column(String(256), nullable=False)
  api_token: Mapped[str] = mapped_column(String(256), default="")
  gpu_tier: Mapped[str] = mapped_column(String(64), default="RTX_5070_8G")
  # 优先级越小越优先调度（异地 5070 默认 10，本机 4060 兜底默认 100）
  priority: Mapped[int] = mapped_column(Integer, default=10)
  is_local: Mapped[bool] = mapped_column(Boolean, default=False)
  enabled: Mapped[bool] = mapped_column(Boolean, default=True)
  status: Mapped[str] = mapped_column(String(32), default="UNKNOWN")
  last_vram_free_mb: Mapped[float] = mapped_column(Float, default=0.0)
  last_error: Mapped[str] = mapped_column(Text, default="")
  last_checked_at: Mapped[datetime | None] = mapped_column(
      DateTime(timezone=True), nullable=True
  )
  created_at: Mapped[datetime] = mapped_column(
      DateTime(timezone=True), default=_utc_now
  )
