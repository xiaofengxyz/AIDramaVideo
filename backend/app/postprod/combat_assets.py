"""本地动作库（BVH）与打斗音效库（SFX）索引及自动匹配服务。"""

from pathlib import Path
from typing import Dict, List

from app.config import settings

# 打斗 VFX 预设 -> 默认 48kHz 商用卡点音效（相对于 backend/data/）
VFX_PRESET_DEFAULT_SFX: Dict[str, str] = {
    "IMPACT_LIGHT": "assets/sfx/sfx_impact_light.wav",
    "IMPACT_HEAVY": "assets/sfx/sfx_impact_heavy.wav",
    "ULTIMATE_FLASH": "assets/sfx/sfx_ultimate_boom.wav",
    "SPEED_SLASH": "assets/sfx/sfx_sword_slash.wav",
}

# 打斗 VFX 预设 -> 默认 Blender 3D 动作文件（相对于 backend/data/）
VFX_PRESET_DEFAULT_BVH: Dict[str, str] = {
    "IMPACT_LIGHT": "assets/motions/punch_combo.bvh",
    "IMPACT_HEAVY": "assets/motions/sword_heavy_cleave.bvh",
    "ULTIMATE_FLASH": "assets/motions/ultimate_jump_slam.bvh",
    "SPEED_SLASH": "assets/motions/sword_slash_right.bvh",
}


def resolve_default_sfx_for_preset(vfx_preset: str) -> str:
  """根据打斗特效预设返回存在的默认卡点音效相对路径，不存在时返回空字符串。"""
  rel = VFX_PRESET_DEFAULT_SFX.get((vfx_preset or "").strip().upper(), "")
  if not rel:
    return ""
  abs_path = (settings.data_dir / rel).resolve()
  return rel if abs_path.exists() else ""


def resolve_default_bvh_for_preset(vfx_preset: str) -> str:
  """根据打斗特效预设返回存在的默认 3D 动作相对路径，不存在时返回空字符串。"""
  rel = VFX_PRESET_DEFAULT_BVH.get((vfx_preset or "").strip().upper(), "")
  if not rel:
    return ""
  abs_path = (settings.data_dir / rel).resolve()
  return rel if abs_path.exists() else ""


def list_local_combat_assets() -> Dict[str, List[Dict[str, str]]]:
  """扫描本地 `data/assets/motions` 与 `data/assets/sfx` 目录，返回前端可用清单。"""
  motions: List[Dict[str, str]] = []
  sfx_items: List[Dict[str, str]] = []

  motions_dir = settings.asset_dir / "motions"
  if motions_dir.exists():
    for f in sorted(motions_dir.glob("*.bvh")):
      rel = f.relative_to(settings.data_dir).as_posix()
      motions.append({"name": f.stem, "filename": f.name, "path": rel})

  sfx_dir = settings.asset_dir / "sfx"
  if sfx_dir.exists():
    for ext in ("*.wav", "*.mp3", "*.flac", "*.ogg"):
      for f in sorted(sfx_dir.glob(ext)):
        rel = f.relative_to(settings.data_dir).as_posix()
        sfx_items.append({"name": f.stem, "filename": f.name, "path": rel})

  return {"motions": motions, "sfx": sfx_items}
