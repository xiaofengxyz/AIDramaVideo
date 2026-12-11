"""自动化视觉废片质检器（借鉴 OpenMontage `tools/analysis/visual_qa.py` 思路）。

零显存占用（纯 FFmpeg/FFprobe 滤镜分析），在单分镜渲染完成后自动筛查：
1. 分辨率与帧率是否严格对齐红果标准（1080x1920 @ 30fps）；
2. 黑屏废帧检测（`blackdetect`）；
3. 画面卡死/大面积静止废帧检测（`freezedetect`）；
4. 综合输出 0~100 质量分与问题清单，低于 75 分自动标红提醒导演点击【防废片重抽】。
"""

import asyncio
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import subprocess
from typing import List

from app.config import settings


@dataclass
class VisualQAReport:
  """单镜头视觉质检报告。"""

  passed: bool
  score: int
  width: int
  height: int
  fps: float
  duration_sec: float
  black_segments: int = 0
  freeze_segments: int = 0
  issues: List[str] = field(default_factory=list)


class VisualQAChecker:
  """面向短剧防废片拦截的轻量级 FFmpeg 视觉质检器。"""

  async def inspect_video(self, video_path: Path) -> VisualQAReport:
    """对渲染完成的单镜头 MP4 执行自动化视觉质检。"""
    if not video_path.exists():
      raise FileNotFoundError(f"待质检视频不存在: {video_path}")

    # 1. ffprobe 读取基础流规格
    probe_cmd = [
        settings.ffprobe_executable,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,r_frame_rate,duration",
        "-of",
        "json",
        str(video_path.resolve()),
    ]
    probe_res = await asyncio.to_thread(
        subprocess.run,
        probe_cmd,
        shell=False,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    streams = json.loads(probe_res.stdout or "{}").get("streams") or [{}]
    stream = streams[0]
    width = int(stream.get("width") or 0)
    height = int(stream.get("height") or 0)
    duration = float(stream.get("duration") or 0.0)
    fps_raw = str(stream.get("r_frame_rate") or "0/1")
    if "/" in fps_raw:
      num, den = fps_raw.split("/", 1)
      fps = round(float(num) / max(1.0, float(den)), 2)
    else:
      fps = float(fps_raw)

    # 2. FFmpeg blackdetect + freezedetect 扫描黑屏与卡死废帧
    qa_cmd = [
        settings.ffmpeg_executable,
        "-i",
        str(video_path.resolve()),
        "-vf",
        "blackdetect=d=0.25:pix_th=0.08,freezedetect=n=0.002:d=0.6",
        "-an",
        "-f",
        "null",
        "-",
    ]
    qa_res = await asyncio.to_thread(
        subprocess.run,
        qa_cmd,
        shell=False,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    stderr_log = qa_res.stderr or ""
    black_hits = len(re.findall(r"black_start:", stderr_log))
    freeze_hits = len(re.findall(r"freeze_start:", stderr_log))

    score = 100
    issues: List[str] = []
    if width != settings.target_width or height != settings.target_height:
      score -= 25
      issues.append(
          f"分辨率不达标: {width}x{height}（要求 {settings.target_width}x{settings.target_height}）"
      )
    if fps < 24.0:
      score -= 15
      issues.append(f"帧率过低: {fps}fps（建议 30fps）")
    if black_hits > 0:
      score -= min(40, black_hits * 20)
      issues.append(f"检测到 {black_hits} 处黑屏废帧")
    if freeze_hits > 0:
      score -= min(30, freeze_hits * 15)
      issues.append(f"检测到 {freeze_hits} 处画面卡死静止段")

    score = max(0, score)
    return VisualQAReport(
        passed=score >= 75,
        score=score,
        width=width,
        height=height,
        fps=fps,
        duration_sec=round(duration, 2),
        black_segments=black_hits,
        freeze_segments=freeze_hits,
        issues=issues,
    )


visual_qa_checker = VisualQAChecker()
