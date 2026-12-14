"""全局配置模块。

遵循 Google Python 编程规范，统一管理本地路径、外部工具可执行文件、
RTX 4060 8GB 显存参数及商用版权合规白名单。
"""

from pathlib import Path
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
  """系统全局配置类。

  支持通过环境变量或 `.env` 文件覆盖默认配置。
  """

  model_config = SettingsConfigDict(
      env_file=(Path(__file__).resolve().parent.parent / ".env", ".env"),
      env_prefix="DRAMA_",
      extra="ignore",
  )

  # 应用基础信息
  app_name: str = "AI Commercial Drama Studio"
  app_version: str = "1.0.0"
  debug: bool = False

  # 目录与存储路径
  base_dir: Path = Path(__file__).resolve().parent.parent
  data_dir: Path = base_dir / "data"
  asset_dir: Path = data_dir / "assets"
  output_dir: Path = data_dir / "outputs"
  temp_dir: Path = data_dir / "temp"
  workflow_dir: Path = base_dir / "workflows"
  blender_script_dir: Path = base_dir / "app" / "blender_scripts"
  database_url: str = f"sqlite:///{(base_dir / 'data' / 'drama_studio.db').as_posix()}"

  # 本地外部工具路径（自动匹配本机实测环境，可通过环境变量覆盖）
  blender_executable: str = "blender"
  blender_default_template: str = ""
  ffmpeg_executable: str = "ffmpeg"
  ffprobe_executable: str = "ffprobe"

  # ComfyUI 服务配置（防 SSRF：仅允许白名单主机）
  comfyui_base_url: str = "http://127.0.0.1:8188"
  allowed_service_hosts: List[str] = ["127.0.0.1", "localhost"]
  comfyui_timeout_sec: float = 900.0
  # 纯远程算力模式：开启后跳过本机 127.0.0.1:8188 兜底节点的创建、探测与回退，
  # 并且远程 ComfyUI 渲染节点跳过无效的本地路径超分请求，直接走本机 FFmpeg 升格。
  remote_only_mode: bool = False

  # 商业成片硬性规格（红果短剧竖屏标准）
  target_width: int = 1080
  target_height: int = 1920
  target_fps: int = 30
  comfy_low_res_width: int = 480
  comfy_low_res_height: int = 832

  # 字幕与版权合规默认设置
  fonts_dir: Path = base_dir / "assets" / "fonts"
  default_subtitle_font: str = "Source Han Sans SC"
  default_subtitle_margin_v_ratio: float = 0.25  # 底部向上 25%（处于 22%~28% 安全区内）
  default_ai_watermark_text: str = "内容由 AI 辅助生成"
  # 版权协议检查模式：False 为软提醒模式（仅界面提示风险，不拦截 Fish Speech / FLUX.1-dev 等入库）
  strict_license_guard: bool = False

  # 8GB 单卡防爆保护参数
  vram_free_before_task: bool = True
  max_upload_size_mb: int = 500
  cors_origins: List[str] = [
      "http://localhost:5173",
      "http://127.0.0.1:5173",
      "http://localhost:5174",
      "http://127.0.0.1:5174",
  ]

  def ensure_directories(self) -> None:
    """确保所有本地数据、资产与输出目录存在。"""
    for directory in (
        self.data_dir,
        self.asset_dir,
        self.asset_dir / "actors",
        self.asset_dir / "casts",
        self.asset_dir / "audio",
        self.asset_dir / "motions",
        self.asset_dir / "sfx",
        self.output_dir,
        self.output_dir / "shots",
        self.output_dir / "episodes",
        self.temp_dir,
    ):
      directory.mkdir(parents=True, exist_ok=True)


settings = Settings()
settings.ensure_directories()
