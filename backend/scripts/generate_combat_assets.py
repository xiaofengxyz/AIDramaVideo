"""本地零成本打斗动作（BVH）与商用打斗音效（SFX）资产生成器。

职责：
1. 程序化生成 12 套符合 Biovision Hierarchy (BVH) 标准的武术/挥剑/受击/蓄力骨骼动作，
   直接存入 `backend/data/assets/motions/`，可供 Blender 无头脚本直接导入驱动角色；
   用户后续从 Mixamo 下载的免费商用 `.bvh` 也可直接放入同一目录即插即用。
2. 纯 Python 标准库（`wave` / `math` / `struct`）合成 8 套 48kHz 16-bit 立体声
   电影级打斗音效（斩击、金属碰撞、轻重拳击、大招气爆重低音、法术蓄力、瞬移破风、砸地崩碎），
   100% 免费商用无版权风险，存入 `backend/data/assets/sfx/`。
"""

import math
from pathlib import Path
import random
import struct
from typing import Callable, Dict, List, Tuple
import wave

SAMPLE_RATE = 48000

# 标准 15 骨骼简化人形 BVH 骨架（兼容 Blender 原生 BVH 导入器）
BVH_HIERARCHY = """HIERARCHY
ROOT Hips
{
  OFFSET 0.00 95.00 0.00
  CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation
  JOINT Spine
  {
    OFFSET 0.00 14.00 0.00
    CHANNELS 3 Zrotation Xrotation Yrotation
    JOINT Chest
    {
      OFFSET 0.00 18.00 0.00
      CHANNELS 3 Zrotation Xrotation Yrotation
      JOINT Head
      {
        OFFSET 0.00 22.00 0.00
        CHANNELS 3 Zrotation Xrotation Yrotation
        End Site
        {
          OFFSET 0.00 16.00 0.00
        }
      }
      JOINT LeftArm
      {
        OFFSET 16.00 14.00 0.00
        CHANNELS 3 Zrotation Xrotation Yrotation
        JOINT LeftForeArm
        {
          OFFSET 26.00 0.00 0.00
          CHANNELS 3 Zrotation Xrotation Yrotation
          End Site
          {
            OFFSET 24.00 0.00 0.00
          }
        }
      }
      JOINT RightArm
      {
        OFFSET -16.00 14.00 0.00
        CHANNELS 3 Zrotation Xrotation Yrotation
        JOINT RightForeArm
        {
          OFFSET -26.00 0.00 0.00
          CHANNELS 3 Zrotation Xrotation Yrotation
          End Site
          {
            OFFSET -24.00 0.00 0.00
          }
        }
      }
    }
  }
  JOINT LeftUpLeg
  {
    OFFSET 10.00 -4.00 0.00
    CHANNELS 3 Zrotation Xrotation Yrotation
    JOINT LeftLeg
    {
      OFFSET 0.00 -42.00 0.00
      CHANNELS 3 Zrotation Xrotation Yrotation
      End Site
      {
        OFFSET 0.00 -44.00 0.00
      }
    }
  }
  JOINT RightUpLeg
  {
    OFFSET -10.00 -4.00 0.00
    CHANNELS 3 Zrotation Xrotation Yrotation
    JOINT RightLeg
    {
      OFFSET 0.00 -42.00 0.00
      CHANNELS 3 Zrotation Xrotation Yrotation
      End Site
      {
        OFFSET 0.00 -44.00 0.00
      }
    }
  }
}
"""

# 12 骨骼通道顺序：
# Hips(6: tx,ty,tz, rz,rx,ry), Spine(3), Chest(3), Head(3),
# LeftArm(3), LeftForeArm(3), RightArm(3), RightForeArm(3),
# LeftUpLeg(3), LeftLeg(3), RightUpLeg(3), RightLeg(3) -> 总计 39 通道


def _pose_frame(
    *,
    hips_pos: Tuple[float, float, float] = (0.0, 95.0, 0.0),
    hips_rot: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    spine: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    chest: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    head: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    l_arm: Tuple[float, float, float] = (-55.0, 0.0, 0.0),
    l_fore: Tuple[float, float, float] = (0.0, 0.0, -15.0),
    r_arm: Tuple[float, float, float] = (55.0, 0.0, 0.0),
    r_fore: Tuple[float, float, float] = (0.0, 0.0, 15.0),
    l_upleg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    l_leg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    r_upleg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    r_leg: Tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> List[float]:
  """将各骨骼欧拉角打包为单帧 39 通道浮点数数组。"""
  return [
      *hips_pos,
      *hips_rot,
      *spine,
      *chest,
      *head,
      *l_arm,
      *l_fore,
      *r_arm,
      *r_fore,
      *l_upleg,
      *l_leg,
      *r_upleg,
      *r_leg,
  ]


def _write_bvh(
    path: Path, frames: List[List[float]], fps: int = 30
) -> None:
  """写入标准 BVH 文件。"""
  lines = [
      BVH_HIERARCHY.rstrip(),
      "MOTION",
      f"Frames: {len(frames)}",
      f"Frame Time: {1.0 / fps:.6f}",
  ]
  for row in frames:
    lines.append(" ".join(f"{v:.3f}" for v in row))
  path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate_bvh_motions(motions_dir: Path) -> List[Path]:
  """生成 12 套标准武术/短剧打斗 BVH 动作库。"""
  motions_dir.mkdir(parents=True, exist_ok=True)
  fps = 30
  total_frames = 75  # 2.5 秒标准打斗镜时长

  def _build(
      fn: Callable[[float], List[float]],
  ) -> List[List[float]]:
    return [fn(i / max(1, total_frames - 1)) for i in range(total_frames)]

  recipes: Dict[str, Callable[[float], List[float]]] = {
      # 1. 拔剑起势/警戒架势
      "combat_idle_stance.bvh": lambda u: _pose_frame(
          hips_pos=(0.0, 91.0 + 1.8 * math.sin(u * math.tau * 2), 0.0),
          hips_rot=(0.0, 4.0, -18.0),
          chest=(0.0, 6.0, 12.0),
          r_arm=(25.0, -35.0, 20.0 + 4.0 * math.sin(u * math.tau * 2)),
          r_fore=(0.0, -30.0, 40.0),
          l_arm=(-35.0, -25.0, -15.0),
          l_upleg=(0.0, -14.0, 0.0),
          l_leg=(0.0, 22.0, 0.0),
          r_upleg=(0.0, 12.0, 0.0),
          r_leg=(0.0, 16.0, 0.0),
      ),
      # 2. 右手凌厉横斩（蓄力 -> 极速挥剑 -> 顿停收势）
      "sword_slash_right.bvh": lambda u: _pose_frame(
          hips_pos=(0.0, 90.0 - 4.0 * math.sin(u * math.pi), 38.0 * min(1.0, u * 1.4)),
          hips_rot=(0.0, 8.0, -35.0 + 95.0 * min(1.0, max(0.0, (u - 0.30) / 0.25))),
          chest=(0.0, 10.0, -25.0 + 80.0 * min(1.0, max(0.0, (u - 0.30) / 0.25))),
          r_arm=(
              10.0 - 30.0 * min(1.0, max(0.0, (u - 0.30) / 0.25)),
              -70.0 + 130.0 * min(1.0, max(0.0, (u - 0.30) / 0.25)),
              -40.0 + 115.0 * min(1.0, max(0.0, (u - 0.30) / 0.25)),
          ),
          r_fore=(0.0, -15.0, 20.0),
          l_arm=(-45.0, -20.0, -25.0),
          l_upleg=(0.0, -22.0, 0.0),
          l_leg=(0.0, 28.0, 0.0),
          r_upleg=(0.0, 18.0, 0.0),
          r_leg=(0.0, 14.0, 0.0),
      ),
      # 3. 双手重剑劈砍（高举蓄力 -> 垂直重劈）
      "sword_heavy_cleave.bvh": lambda u: _pose_frame(
          hips_pos=(0.0, 94.0 - 10.0 * max(0.0, u - 0.45), 45.0 * min(1.0, u * 1.3)),
          spine=(0.0, -18.0 + 48.0 * min(1.0, max(0.0, (u - 0.40) / 0.20)), 0.0),
          r_arm=(
              -65.0 + 155.0 * min(1.0, max(0.0, (u - 0.40) / 0.20)),
              -85.0 + 150.0 * min(1.0, max(0.0, (u - 0.40) / 0.20)),
              10.0,
          ),
          l_arm=(
              65.0 - 155.0 * min(1.0, max(0.0, (u - 0.40) / 0.20)),
              -85.0 + 150.0 * min(1.0, max(0.0, (u - 0.40) / 0.20)),
              -10.0,
          ),
          l_upleg=(0.0, -25.0, 0.0),
          l_leg=(0.0, 32.0, 0.0),
      ),
      # 4. 疾步前冲突进
      "dash_forward.bvh": lambda u: _pose_frame(
          hips_pos=(0.0, 86.0 + 3.0 * math.sin(u * math.tau * 4), 140.0 * u),
          spine=(0.0, 24.0, 0.0),
          chest=(0.0, 12.0, 0.0),
          l_arm=(-50.0, 45.0 * math.sin(u * math.tau * 4), 0.0),
          r_arm=(50.0, -45.0 * math.sin(u * math.tau * 4), 0.0),
          l_upleg=(0.0, 38.0 * math.sin(u * math.tau * 4), 0.0),
          l_leg=(0.0, max(0.0, -45.0 * math.sin(u * math.tau * 4)), 0.0),
          r_upleg=(0.0, -38.0 * math.sin(u * math.tau * 4), 0.0),
          r_leg=(0.0, max(0.0, 45.0 * math.sin(u * math.tau * 4)), 0.0),
      ),
      # 5. 左右连环重拳
      "punch_combo.bvh": lambda u: _pose_frame(
          hips_pos=(0.0, 90.0, 24.0 * u),
          hips_rot=(0.0, 6.0, 35.0 * math.sin(u * math.tau * 2)),
          chest=(0.0, 8.0, 40.0 * math.sin(u * math.tau * 2)),
          r_arm=(15.0, -75.0 * max(0.0, math.sin(u * math.tau * 2)), 25.0),
          l_arm=(-15.0, -75.0 * max(0.0, -math.sin(u * math.tau * 2)), -25.0),
          l_upleg=(0.0, -18.0, 0.0),
          l_leg=(0.0, 24.0, 0.0),
      ),
      # 6. 高位回旋踢
      "kick_high.bvh": lambda u: _pose_frame(
          hips_pos=(0.0, 94.0 + 8.0 * math.sin(u * math.pi), 30.0 * u),
          hips_rot=(0.0, -12.0 * math.sin(u * math.pi), 180.0 * min(1.0, u * 1.4)),
          r_upleg=(0.0, -105.0 * math.sin(u * math.pi), 15.0),
          r_leg=(0.0, 15.0 * (1.0 - math.sin(u * math.pi)), 0.0),
          l_arm=(-25.0, -30.0, 0.0),
          r_arm=(25.0, 30.0, 0.0),
      ),
      # 7. 横刀/举臂格挡受震
      "parry_block.bvh": lambda u: _pose_frame(
          hips_pos=(0.0, 89.0, -26.0 * min(1.0, max(0.0, (u - 0.35) / 0.25))),
          spine=(0.0, -10.0 * math.sin(u * math.pi), -15.0),
          r_arm=(10.0, -65.0, -35.0),
          r_fore=(0.0, -45.0, 65.0),
          l_arm=(-15.0, -55.0, 35.0),
          l_fore=(0.0, -35.0, -55.0),
          l_upleg=(0.0, -20.0, 0.0),
          l_leg=(0.0, 28.0, 0.0),
      ),
      # 8. 受击踉跄后退（治反派站桩）
      "hit_stagger_back.bvh": lambda u: _pose_frame(
          hips_pos=(0.0, 90.0 - 6.0 * math.sin(u * math.pi), -65.0 * min(1.0, u * 1.3)),
          spine=(0.0, -28.0 * math.sin(u * math.pi), 14.0 * math.sin(u * math.pi)),
          head=(0.0, -22.0 * math.sin(u * math.pi), 0.0),
          l_arm=(-15.0, -40.0 * math.sin(u * math.pi), -35.0),
          r_arm=(15.0, -35.0 * math.sin(u * math.pi), 35.0),
          l_upleg=(0.0, 22.0 * math.sin(u * math.tau), 0.0),
          r_upleg=(0.0, -22.0 * math.sin(u * math.tau), 0.0),
      ),
      # 9. 重击倒飞砸地
      "knockback_fall.bvh": lambda u: _pose_frame(
          hips_pos=(
              0.0,
              max(22.0, 92.0 + 35.0 * math.sin(min(1.0, u * 1.4) * math.pi) - 85.0 * u),
              -150.0 * u,
          ),
          hips_rot=(0.0, -82.0 * min(1.0, u * 1.5), 0.0),
          l_arm=(-10.0, -65.0, -25.0),
          r_arm=(10.0, -65.0, 25.0),
          l_upleg=(0.0, -35.0 * (1.0 - u), 0.0),
          r_upleg=(0.0, -25.0 * (1.0 - u), 0.0),
      ),
      # 10. 法术/灵力蓄力爆发（双掌合聚 -> 双臂震开）
      "cast_spell_charge.bvh": lambda u: _pose_frame(
          hips_pos=(0.0, 92.0 + 6.0 * max(0.0, u - 0.55), 0.0),
          spine=(0.0, 12.0 - 28.0 * min(1.0, max(0.0, (u - 0.50) / 0.20)), 0.0),
          l_arm=(
              -20.0 + 30.0 * min(1.0, max(0.0, (u - 0.50) / 0.20)),
              -60.0 + 75.0 * min(1.0, max(0.0, (u - 0.50) / 0.20)),
              45.0 - 110.0 * min(1.0, max(0.0, (u - 0.50) / 0.20)),
          ),
          r_arm=(
              20.0 - 30.0 * min(1.0, max(0.0, (u - 0.50) / 0.20)),
              -60.0 + 75.0 * min(1.0, max(0.0, (u - 0.50) / 0.20)),
              -45.0 + 110.0 * min(1.0, max(0.0, (u - 0.50) / 0.20)),
          ),
          head=(0.0, -18.0 * max(0.0, u - 0.50), 0.0),
      ),
      # 11. 凌空跃起大招砸地
      "ultimate_jump_slam.bvh": lambda u: _pose_frame(
          hips_pos=(
              0.0,
              85.0 + 95.0 * math.sin(min(1.0, u * 1.45) * math.pi),
              85.0 * min(1.0, u * 1.3),
          ),
          spine=(0.0, -20.0 + 55.0 * max(0.0, (u - 0.50) / 0.25), 0.0),
          r_arm=(-75.0 + 165.0 * min(1.0, max(0.0, (u - 0.45) / 0.25)), -65.0, 0.0),
          l_arm=(75.0 - 165.0 * min(1.0, max(0.0, (u - 0.45) / 0.25)), -65.0, 0.0),
          l_upleg=(0.0, -45.0 * math.sin(u * math.pi), 0.0),
          l_leg=(0.0, 65.0 * math.sin(u * math.pi), 0.0),
      ),
      # 12. 沉稳压迫缓步走近
      "walk_forward.bvh": lambda u: _pose_frame(
          hips_pos=(0.0, 93.0 + 2.0 * math.sin(u * math.tau * 2), 65.0 * u),
          l_arm=(-55.0, 18.0 * math.sin(u * math.tau * 2), 0.0),
          r_arm=(55.0, -18.0 * math.sin(u * math.tau * 2), 0.0),
          l_upleg=(0.0, 22.0 * math.sin(u * math.tau * 2), 0.0),
          r_upleg=(0.0, -22.0 * math.sin(u * math.tau * 2), 0.0),
      ),
  }

  created: List[Path] = []
  for filename, pose_fn in recipes.items():
    out = motions_dir / filename
    _write_bvh(out, _build(pose_fn), fps=fps)
    created.append(out)

  readme = motions_dir / "README.md"
  readme.write_text(
      "# 本地动作库（BVH Motions）\n\n"
      "本目录已内置 12 套标准 Biovision Hierarchy (`.bvh`) 武术/打斗基础动作。\n"
      "你也可以随时从 **Mixamo（免费商用）** 下载任意武术/挥剑/受击动画（转为 `.bvh` 后放入本目录），"
      "系统会在 `/api/projects/assets/library` 中自动扫描识别并供分镜直接调用。\n",
      encoding="utf-8",
  )
  return created


def _write_stereo_wav(path: Path, samples_l: List[float], samples_r: List[float]) -> None:
  """将归一化 [-1.0, 1.0] 双声道浮点采样写入 48kHz 16-bit WAV。"""
  n = min(len(samples_l), len(samples_r))
  pcm = bytearray(n * 4)
  for i in range(n):
    lv = max(-1.0, min(1.0, samples_l[i]))
    rv = max(-1.0, min(1.0, samples_r[i]))
    struct.pack_into("<hh", pcm, i * 4, int(lv * 32767), int(rv * 32767))
  with wave.open(str(path), "wb") as wf:
    wf.setnchannels(2)
    wf.setsampwidth(2)
    wf.setframerate(SAMPLE_RATE)
    wf.writeframes(bytes(pcm))


def _synth_sfx(
    duration_sec: float,
    gen_fn: Callable[[float, float, random.Random], Tuple[float, float]],
    seed: int,
) -> Tuple[List[float], List[float]]:
  """按时间 t（秒）与进度 u（0~1）合成双声道音频采样。"""
  rng = random.Random(seed)
  total = int(round(duration_sec * SAMPLE_RATE))
  left: List[float] = [0.0] * total
  right: List[float] = [0.0] * total
  for i in range(total):
    t = i / SAMPLE_RATE
    u = i / max(1, total - 1)
    l_val, r_val = gen_fn(t, u, rng)
    left[i] = l_val
    right[i] = r_val
  return left, right


def generate_combat_sfx(sfx_dir: Path) -> List[Path]:
  """程序化合成 8 套 48kHz 电影级免费商用打斗音效库。"""
  sfx_dir.mkdir(parents=True, exist_ok=True)
  created: List[Path] = []

  # 1. 凌厉剑气破风斩击（sfx_sword_slash.wav）
  def _sword_slash(t: float, u: float, rng: random.Random) -> Tuple[float, float]:
    env = math.sin(min(1.0, u * 2.2) * math.pi) * math.exp(-3.8 * u)
    freq = 2800.0 * math.exp(-3.2 * u) + 320.0
    blade = 0.45 * math.sin(math.tau * freq * t) + 0.25 * math.sin(math.tau * freq * 1.47 * t)
    whoosh = 0.55 * (rng.uniform(-1.0, 1.0)) * math.exp(-5.0 * abs(u - 0.25))
    v = (blade + whoosh) * env * 0.9
    pan = 0.75 + 0.25 * math.sin(u * math.pi)
    return v * pan, v * (1.2 - pan * 0.5)

  # 2. 冷兵器金属碰撞（sfx_metal_clash.wav）
  def _metal_clash(t: float, u: float, rng: random.Random) -> Tuple[float, float]:
    env = math.exp(-5.2 * t)
    strike = (rng.uniform(-1.0, 1.0)) * math.exp(-85.0 * t) * 0.9
    partials = (
        0.35 * math.sin(math.tau * 1120.0 * t)
        + 0.28 * math.sin(math.tau * 2180.0 * t)
        + 0.22 * math.sin(math.tau * 3490.0 * t)
        + 0.16 * math.sin(math.tau * 5110.0 * t)
    )
    v = (strike + partials * env) * 0.88
    return v, v * 0.94

  # 3. 普攻拳脚轻击（sfx_impact_light.wav）
  def _impact_light(t: float, u: float, rng: random.Random) -> Tuple[float, float]:
    freq = 150.0 * math.exp(-14.0 * t) + 45.0
    punch = math.sin(math.tau * freq * t) * math.exp(-14.0 * t) * 0.92
    slap = rng.uniform(-1.0, 1.0) * math.exp(-65.0 * t) * 0.55
    v = (punch + slap) * 0.9
    return v, v

  # 4. 重击破防（强 Sub-bass 下潜 + 碎裂脆响，sfx_impact_heavy.wav）
  def _impact_heavy(t: float, u: float, rng: random.Random) -> Tuple[float, float]:
    sub_freq = 92.0 * math.exp(-7.5 * t) + 32.0
    sub = math.tanh(1.8 * math.sin(math.tau * sub_freq * t)) * math.exp(-5.8 * t) * 0.95
    crack = rng.uniform(-1.0, 1.0) * math.exp(-32.0 * t) * 0.72
    metal = 0.25 * math.sin(math.tau * 780.0 * t) * math.exp(-18.0 * t)
    v = max(-1.0, min(1.0, (sub + crack + metal) * 0.92))
    return v, v * 0.96

  # 5. 大招气爆重低音（sfx_ultimate_boom.wav）
  def _ultimate_boom(t: float, u: float, rng: random.Random) -> Tuple[float, float]:
    sub_freq = 68.0 * math.exp(-3.5 * t) + 24.0
    boom = math.tanh(2.4 * math.sin(math.tau * sub_freq * t)) * math.exp(-2.6 * t) * 0.95
    roar = rng.uniform(-1.0, 1.0) * math.exp(-3.8 * t) * 0.65
    shimmer = 0.22 * math.sin(math.tau * (420.0 + 260.0 * math.exp(-4.0 * t)) * t) * math.exp(-4.0 * t)
    v = max(-1.0, min(1.0, (boom + roar + shimmer) * 0.92))
    return v, v

  # 6. 灵力/法术蓄力嗡鸣（sfx_spell_charge.wav）
  def _spell_charge(t: float, u: float, rng: random.Random) -> Tuple[float, float]:
    env = (u ** 1.4) * (1.0 - max(0.0, (u - 0.88) / 0.12))
    f1 = 120.0 + 520.0 * (u ** 1.8)
    tone = 0.55 * math.sin(math.tau * f1 * t) + 0.30 * math.sin(math.tau * f1 * 1.5 * t)
    air = 0.18 * rng.uniform(-1.0, 1.0)
    v = (tone + air) * env * 0.85
    return v, v * (0.9 + 0.1 * math.sin(t * 25.0))

  # 7. 超音速瞬移破空（sfx_whoosh_dash.wav）
  def _whoosh_dash(t: float, u: float, rng: random.Random) -> Tuple[float, float]:
    env = math.sin(u * math.pi) ** 1.6
    wind = rng.uniform(-1.0, 1.0) * 0.72 + 0.28 * math.sin(math.tau * (240.0 + 480.0 * u) * t)
    v = wind * env * 0.85
    return v * (1.0 - 0.4 * u), v * (0.6 + 0.4 * u)

  # 8. 倒飞砸地崩碎（sfx_knockback_crash.wav）
  def _knockback_crash(t: float, u: float, rng: random.Random) -> Tuple[float, float]:
    thud = math.tanh(2.0 * math.sin(math.tau * (75.0 * math.exp(-8.0 * t) + 28.0) * t)) * math.exp(-6.5 * t)
    debris = rng.uniform(-1.0, 1.0) * (0.65 * math.exp(-9.0 * t) + 0.35 * math.exp(-4.0 * max(0.0, t - 0.15)))
    v = max(-1.0, min(1.0, (thud * 0.85 + debris * 0.65) * 0.9))
    return v, v * 0.95

  sfx_specs = [
      ("sfx_sword_slash.wav", 0.55, _sword_slash, 101),
      ("sfx_metal_clash.wav", 0.75, _metal_clash, 102),
      ("sfx_impact_light.wav", 0.38, _impact_light, 103),
      ("sfx_impact_heavy.wav", 0.85, _impact_heavy, 104),
      ("sfx_ultimate_boom.wav", 1.35, _ultimate_boom, 105),
      ("sfx_spell_charge.wav", 1.10, _spell_charge, 106),
      ("sfx_whoosh_dash.wav", 0.50, _whoosh_dash, 107),
      ("sfx_knockback_crash.wav", 0.95, _knockback_crash, 108),
  ]

  for filename, dur, fn, seed in sfx_specs:
    out = sfx_dir / filename
    l_ch, r_ch = _synth_sfx(dur, fn, seed)
    _write_stereo_wav(out, l_ch, r_ch)
    created.append(out)
  return created


def main() -> None:
  """命令行入口：生成全部本地 BVH 动作库与商用 SFX 音效库。"""
  backend_root = Path(__file__).resolve().parents[1]
  asset_root = backend_root / "data" / "assets"
  motions = generate_bvh_motions(asset_root / "motions")
  sfx_list = generate_combat_sfx(asset_root / "sfx")
  print(f"已生成 {len(motions)} 套标准 BVH 动作库 -> {asset_root / 'motions'}")
  print(f"已生成 {len(sfx_list)} 套 48kHz 商用打斗 SFX -> {asset_root / 'sfx'}")


if __name__ == "__main__":
  main()
