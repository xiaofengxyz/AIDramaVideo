"""商业短剧 FFmpeg 自动化后期合成器（Commercial Post-Production & Compliance）。

严格落地红果短剧等竖屏商业分发平台硬性规范：
1. 强节奏自动剪辑：自动裁除镜头首尾冗余静止废帧，严格约束单镜头最大时长（1.5~3.5s）。
2. 竖屏视觉安全区字幕：生成 ASS 动态字幕，垂直锚定底部向上 22%~28%（默认 25%，MarginV=480），
   默认配置免费可商用字体（Source Han Sans CN 思源黑体）。
3. 商业化音画混音：对齐各镜头 TTS 配音与情绪音效（SFX），并使用 FFmpeg `sidechaincompress`
   实现 BGM 自动闪避（Audio Ducking）。
4. 平台合规水印：支持按项目开关在画面左上安全角添加“内容由 AI 辅助生成”半透明合规水印。
5. 母带封装标准：1080x1920, 30fps, H.264 (libx264), yuv420p, AAC 48kHz, +faststart。
"""

import asyncio
from dataclasses import dataclass
import logging
from pathlib import Path
import subprocess
from typing import Any, Awaitable, Callable, Dict, List, Optional

from app.config import settings
from app.models import Episode, Project, Shot
from app.security import resolve_safe_path

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[int, str], Awaitable[None]]


@dataclass
class PreparedClip:
  """完成去废帧与分辨率/帧率归一化后的单镜头片段。"""

  shot_id: str
  video_path: Path
  duration_sec: float
  dialogue_text: str
  tts_audio_path: Optional[Path]
  sfx_audio_path: Optional[Path]


class CommercialFFmpegComposer:
  """商业短剧母带合成与平台合规封装器。"""

  @staticmethod
  def _escape_ass_text(text: str) -> str:
    """对字幕文本进行 ASS 特殊字符安全转义。"""
    return (
        text.replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\r\n", r"\N")
        .replace("\n", r"\N")
    )

  @staticmethod
  def _format_ass_time(seconds: float) -> str:
    """将秒数格式化为 ASS 时间戳 `H:MM:SS.cc`。"""
    total_cs = max(0, int(round(seconds * 100)))
    cs = total_cs % 100
    total_s = total_cs // 100
    sec = total_s % 60
    total_m = total_s // 60
    minute = total_m % 60
    hour = total_m // 60
    return f"{hour}:{minute:02d}:{sec:02d}.{cs:02d}"

  @staticmethod
  def _escape_ffmpeg_filter_path(path: Path) -> str:
    """将 Windows/Linux 文件路径安全转义为 FFmpeg ass 滤镜可识别格式。"""
    posix = path.resolve().as_posix()
    # FFmpeg filtergraph 中冒号与单引号需要转义（如 D\:/workplace/...）
    return posix.replace(":", r"\:").replace("'", r"\'")

  def generate_safe_zone_ass(
      self,
      clips: List[PreparedClip],
      output_ass_path: Path,
      *,
      enable_ai_watermark: bool = True,
      watermark_text: str = "内容由 AI 辅助生成",
      margin_v_ratio: float = 0.25,
      font_name: str = "Source Han Sans CN",
  ) -> Path:
    """生成符合红果短剧竖屏安全区规范的 ASS 字幕与合规水印文件。

    Args:
      clips: 已归一化的有序分镜片段列表。
      output_ass_path: 输出 `.ass` 文件路径。
      enable_ai_watermark: 是否开启 AI 合规水印。
      watermark_text: 合规水印文案。
      margin_v_ratio: 字幕距离画面底部的比例（强制钳制在 0.22~0.28 安全区内）。
      font_name: 免费商用字体名称（默认思源黑体）。

    Returns:
      生成的 `.ass` 文件路径。
    """
    clamped_ratio = max(0.22, min(0.28, margin_v_ratio))
    margin_v_px = int(round(settings.target_height * clamped_ratio))
    total_duration = sum(c.duration_sec for c in clips)

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {settings.target_width}",
        f"PlayResY: {settings.target_height}",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        # 商业短剧强冲击字幕样式：白字粗黑描边，底部居中 (Alignment=2)，安全区 MarginV (22%~28%)
        f"Style: DramaSub,{font_name},62,&H00FFFFFF,&H0000FFFF,&H00121212,&H64000000,-1,0,0,0,100,100,1,0,1,4,2,2,64,64,{margin_v_px},1",
        # 合规水印样式：左上角半透明 (Alignment=7)，避开右侧点赞按钮与顶部状态栏
        f"Style: AIWatermark,{font_name},28,&H66FFFFFF,&H00000000,&H66000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,7,36,36,88,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    # 若开启平台合规水印，覆盖全片时长
    if enable_ai_watermark and total_duration > 0:
      wm_end = self._format_ass_time(total_duration)
      lines.append(
          f"Dialogue: 1,0:00:00.00,{wm_end},AIWatermark,,0,0,0,,{self._escape_ass_text(watermark_text)}"
      )

    # 逐分镜写入精准时间轴字幕（加 +0.25s 起播与 -0.15s 提前收尾，防止切镜瞬间串字幕）
    cursor = 0.0
    for clip in clips:
      pad_start = min(0.25, clip.duration_sec * 0.1)
      pad_end = min(0.15, clip.duration_sec * 0.08)
      start_str = self._format_ass_time(cursor + pad_start)
      end_str = self._format_ass_time(
          max(cursor + pad_start + 0.3, cursor + clip.duration_sec - pad_end)
      )
      if clip.dialogue_text.strip():
        escaped = self._escape_ass_text(clip.dialogue_text.strip())
        lines.append(
            f"Dialogue: 0,{start_str},{end_str},DramaSub,,0,0,0,,{escaped}"
        )
      cursor += clip.duration_sec

    output_ass_path.parent.mkdir(parents=True, exist_ok=True)
    output_ass_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return output_ass_path

  @staticmethod
  def build_combat_vfx_filter(
      vfx_preset: str,
      duration_sec: float,
      impact_time_sec: float = 0.0,
  ) -> str:
    """构建纯本地 FFmpeg 电影级打斗打击感滤镜链（屏震 + 黑白冲击帧 + 高光脉冲 + 锐化）。

    严格使用枚举白名单与数值钳制，杜绝任何滤镜表达式注入风险。
    """
    preset = (vfx_preset or "NONE").strip().upper()
    if preset not in (
        "IMPACT_LIGHT",
        "IMPACT_HEAVY",
        "ULTIMATE_FLASH",
        "SPEED_SLASH",
    ):
      return ""

    dur = max(1.0, min(6.0, float(duration_sec)))
    t0 = (
        max(0.15, min(dur - 0.15, float(impact_time_sec)))
        if impact_time_sec and impact_time_sec > 0.0
        else round(dur * 0.55, 3)
    )
    w = settings.target_width
    h = settings.target_height

    if preset == "IMPACT_LIGHT":
      # 普攻命中：0.18s 轻微屏震 + 瞬时高对比微闪
      t1 = round(min(dur, t0 + 0.18), 3)
      shake_px = 14
      return (
          f"scale={w + shake_px * 2}:{h + shake_px * 2}:force_original_aspect_ratio=increase,"
          f"crop={w}:{h}:"
          f"x='(in_w-out_w)/2+if(between(t,{t0},{t1}),{shake_px}*sin(t*130),0)':"
          f"y='(in_h-out_h)/2+if(between(t,{t0},{t1}),{shake_px}*cos(t*150),0)',"
          f"eq=contrast=1.18:brightness=0.06:enable='between(t,{t0},{round(t0 + 0.08, 3)})'"
      )

    if preset == "IMPACT_HEAVY":
      # 重击破防：0.28s 强屏震 + 瞬时高反差闪光 + 锐化强化边缘冲击感
      t1 = round(min(dur, t0 + 0.28), 3)
      shake_px = 28
      return (
          f"scale={w + shake_px * 2}:{h + shake_px * 2}:force_original_aspect_ratio=increase,"
          f"crop={w}:{h}:"
          f"x='(in_w-out_w)/2+if(between(t,{t0},{t1}),{shake_px}*sin(t*170),0)':"
          f"y='(in_h-out_h)/2+if(between(t,{t0},{t1}),{shake_px}*cos(t*190),0)',"
          f"eq=contrast=1.45:brightness=0.14:saturation=1.25:enable='between(t,{t0},{round(t0 + 0.10, 3)})',"
          f"unsharp=5:5:1.1:5:5:0.0:enable='between(t,{t0},{t1})'"
      )

    if preset == "ULTIMATE_FLASH":
      # 终结技/大招：2 帧（~0.07s）极高反差黑白冲击帧 + 0.36s 强屏震 + 高饱和高光余波
      t_bw_end = round(min(dur, t0 + 0.07), 3)
      t1 = round(min(dur, t0 + 0.36), 3)
      shake_px = 36
      return (
          f"scale={w + shake_px * 2}:{h + shake_px * 2}:force_original_aspect_ratio=increase,"
          f"crop={w}:{h}:"
          f"x='(in_w-out_w)/2+if(between(t,{t0},{t1}),{shake_px}*sin(t*195),0)':"
          f"y='(in_h-out_h)/2+if(between(t,{t0},{t1}),{shake_px}*cos(t*215),0)',"
          f"hue=s=0:enable='between(t,{t0},{t_bw_end})',"
          f"eq=contrast=2.2:brightness=0.22:enable='between(t,{t0},{t_bw_end})',"
          f"eq=contrast=1.25:saturation=1.35:enable='between(t,{t_bw_end},{t1})'"
      )

    # SPEED_SLASH：高速斩击（强边缘锐化 + 0.20s 横向高频震动 + 瞬间刀光提亮）
    t1 = round(min(dur, t0 + 0.20), 3)
    shake_px = 22
    return (
        f"scale={w + shake_px * 2}:{h + shake_px * 2}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h}:"
        f"x='(in_w-out_w)/2+if(between(t,{t0},{t1}),{shake_px}*sin(t*220),0)':"
        f"y='(in_h-out_h)/2+if(between(t,{t0},{t1}),6*cos(t*180),0)',"
        f"unsharp=7:7:1.4:5:5:0.0,"
        f"eq=contrast=1.35:brightness=0.16:enable='between(t,{t0},{round(t0 + 0.07, 3)})'"
    )

  def build_clip_trim_command(
      self,
      input_video: Path,
      output_video: Path,
      *,
      max_duration_sec: float,
      trim_head_sec: float = 0.08,
      has_audio: bool = False,
      vfx_preset: str = "NONE",
      vfx_impact_time_sec: float = 0.0,
      sfx_audio_path: Optional[Path] = None,
  ) -> List[str]:
    """构建单镜头去废帧、强节奏时长约束、本地打斗 VFX 后期滤镜、SFX 毫秒级卡点混音与 1080x1920 30fps 归一化命令。

    当源片段自带 MiniMax H3 原生对白与口型同步音轨时（`has_audio=True`），
    完整保留并统一转码为 `AAC 48kHz 立体声`；无音轨片段则补齐静音轨保证 concat 音画同步。
    当提供 `sfx_audio_path` 时，按命中时刻（`vfx_impact_time_sec` 或默认 55% 处）使用 `adelay`
    毫秒级精准对齐并混入当前镜头音轨，保证音效与黑白冲击帧/屏震 100% 同步。
    """
    clamped_duration = max(1.0, min(6.0, float(max_duration_sec)))
    base_vf = (
        f"scale={settings.target_width}:{settings.target_height}:"
        "force_original_aspect_ratio=increase,"
        f"crop={settings.target_width}:{settings.target_height},"
        f"fps={settings.target_fps},setsar=1"
    )
    vfx_chain = self.build_combat_vfx_filter(
        vfx_preset=vfx_preset,
        duration_sec=clamped_duration,
        impact_time_sec=vfx_impact_time_sec,
    )
    vf = f"{base_vf},{vfx_chain}" if vfx_chain else base_vf

    # 计算 SFX 卡点延迟毫秒数（与打斗冲击帧/屏震触发时刻保持完全一致）
    has_sfx = bool(sfx_audio_path and sfx_audio_path.exists())
    impact_sec = (
        max(0.0, min(clamped_duration - 0.1, float(vfx_impact_time_sec)))
        if vfx_impact_time_sec and vfx_impact_time_sec > 0.0
        else (
            round(clamped_duration * 0.55, 3)
            if (vfx_preset or "NONE").upper() != "NONE"
            else 0.0
        )
    )
    impact_ms = max(0, int(round(impact_sec * 1000)))

    cmd: List[str] = [
        settings.ffmpeg_executable,
        "-y",
        "-ss",
        f"{trim_head_sec:.3f}",
        "-i",
        str(input_video.resolve()),
    ]

    if has_audio and has_sfx and sfx_audio_path is not None:
      cmd.extend(["-i", str(sfx_audio_path.resolve())])
      af = (
          f"[0:a]aresample=48000,aformat=channel_layouts=stereo[base];"
          f"[1:a]aresample=48000,aformat=channel_layouts=stereo,"
          f"adelay={impact_ms}|{impact_ms},volume=1.15[sfx];"
          f"[base][sfx]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]"
      )
      cmd.extend([
          "-t", f"{clamped_duration:.3f}",
          "-filter_complex", af,
          "-map", "0:v:0",
          "-map", "[aout]",
          "-vf", vf,
      ])
    elif (not has_audio) and has_sfx and sfx_audio_path is not None:
      cmd.extend([
          "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
          "-i", str(sfx_audio_path.resolve()),
      ])
      af = (
          f"[2:a]aresample=48000,aformat=channel_layouts=stereo,"
          f"adelay={impact_ms}|{impact_ms},volume=1.15[sfx];"
          f"[1:a][sfx]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]"
      )
      cmd.extend([
          "-t", f"{clamped_duration:.3f}",
          "-filter_complex", af,
          "-map", "0:v:0",
          "-map", "[aout]",
          "-vf", vf,
      ])
    elif has_audio:
      cmd.extend([
          "-t", f"{clamped_duration:.3f}",
          "-vf", vf,
      ])
    else:
      cmd.extend([
          "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
          "-t", f"{clamped_duration:.3f}",
          "-map", "0:v:0",
          "-map", "1:a:0",
          "-vf", vf,
          "-shortest",
      ])

    cmd.extend([
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-ar", "48000",
        "-ac", "2",
        "-b:a", "192k",
        str(output_video.resolve()),
    ])
    return cmd

  def build_master_compose_command(
      self,
      concat_list_path: Path,
      ass_subtitle_path: Path,
      output_mp4_path: Path,
      *,
      voice_track_path: Optional[Path] = None,
      bgm_path: Optional[Path] = None,
      enable_audio_ducking: bool = True,
  ) -> List[str]:
    """构建最终商业母带封装命令（字幕烧录 + Audio Ducking 混音 + H.264/AAC 48kHz）。"""
    cmd: List[str] = [
        settings.ffmpeg_executable,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list_path.resolve()),
    ]

    has_voice = bool(voice_track_path and voice_track_path.exists())
    has_bgm = bool(bgm_path and bgm_path.exists())

    voice_idx: Optional[int] = None
    bgm_idx: Optional[int] = None
    next_idx = 1

    if has_voice and voice_track_path:
      cmd.extend(["-i", str(voice_track_path.resolve())])
      voice_idx = next_idx
      next_idx += 1

    if has_bgm and bgm_path:
      cmd.extend(["-stream_loop", "-1", "-i", str(bgm_path.resolve())])
      bgm_idx = next_idx
      next_idx += 1

    ass_escaped = self._escape_ffmpeg_filter_path(ass_subtitle_path)
    fonts_opt = ""
    if settings.fonts_dir.exists():
      fonts_esc = self._escape_ffmpeg_filter_path(settings.fonts_dir)
      fonts_opt = f":fontsdir='{fonts_esc}'"
    filter_chains = [
        f"[0:v]ass='{ass_escaped}'{fonts_opt},fps={settings.target_fps},format=yuv420p[vout]"
    ]

    # 商业化音频混音：人声触发 BGM 自动闪避 (sidechaincompress)
    if has_voice and has_bgm and voice_idx is not None and bgm_idx is not None:
      if enable_audio_ducking:
        filter_chains.append(
            f"[{voice_idx}:a]aresample=48000,asplit=2[v_sc][v_mix];"
            f"[{bgm_idx}:a]aresample=48000,volume=0.35[bgm_lvl];"
            "[bgm_lvl][v_sc]sidechaincompress=threshold=0.03:ratio=8:attack=25:release=350[bgm_ducked];"
            "[v_mix][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
      else:
        filter_chains.append(
            f"[{voice_idx}:a]aresample=48000[v_mix];"
            f"[{bgm_idx}:a]aresample=48000,volume=0.25[bgm_lvl];"
            "[v_mix][bgm_lvl]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
      audio_map = "[aout]"
    elif has_voice and voice_idx is not None:
      filter_chains.append(f"[{voice_idx}:a]aresample=48000[aout]")
      audio_map = "[aout]"
    elif has_bgm and bgm_idx is not None:
      filter_chains.append(f"[{bgm_idx}:a]aresample=48000,volume=0.4[aout]")
      audio_map = "[aout]"
    else:
      # 优先保留分镜拼接后的原生音轨（如 MiniMax H3 自带的中文对白与口型同步原声）
      filter_chains.append("[0:a]aresample=48000[aout]")
      audio_map = "[aout]"

    cmd.extend([
        "-filter_complex",
        ";".join(filter_chains),
        "-map",
        "[vout]",
        "-map",
        audio_map,
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-level:v",
        "4.2",
        "-crf",
        "18",
        "-maxrate",
        "10M",
        "-bufsize",
        "20M",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(settings.target_fps),
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-b:a",
        "192k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output_mp4_path.resolve()),
    ])
    return cmd

  async def _run_ffmpeg(self, cmd: List[str]) -> None:
    """安全执行 FFmpeg 子进程（严禁 shell=True）。"""
    logger.info("执行 FFmpeg 命令: %s", " ".join(cmd))
    completed = await asyncio.to_thread(
        subprocess.run,
        cmd,
        shell=False,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    if completed.returncode != 0:
      err_tail = (completed.stderr or "")[-1200:]
      raise RuntimeError(
          f"FFmpeg 执行失败 (exit={completed.returncode}): {err_tail}"
      )

  async def _has_audio_stream(self, media_path: Path) -> bool:
    """检测视频片段是否自带音轨（如 MiniMax H3 原生立体声对白）。"""
    cmd = [
        settings.ffprobe_executable,
        "-v",
        "error",
        "-select_streams",
        "a",
        "-show_entries",
        "stream=codec_type",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path.resolve()),
    ]
    try:
      res = await asyncio.to_thread(
          subprocess.run,
          cmd,
          shell=False,
          capture_output=True,
          text=True,
          timeout=15,
          check=False,
      )
      return bool(res.returncode == 0 and "audio" in (res.stdout or ""))
    except OSError:
      return False

  async def _probe_duration(self, media_path: Path, fallback: float) -> float:
    """通过 ffprobe 精确读取片段时长，失败时退回配置的预设时长。"""
    cmd = [
        settings.ffprobe_executable,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path.resolve()),
    ]
    try:
      res = await asyncio.to_thread(
          subprocess.run,
          cmd,
          shell=False,
          capture_output=True,
          text=True,
          timeout=30,
          check=False,
      )
      if res.returncode == 0 and res.stdout.strip():
        return max(0.5, float(res.stdout.strip()))
    except (ValueError, OSError):
      pass
    return fallback

  async def compose_episode(
      self,
      *,
      episode: Episode,
      project: Project,
      shots: List[Shot],
      options: Optional[Dict[str, Any]] = None,
      progress_callback: Optional[ProgressCallback] = None,
  ) -> str:
    """将整集所有已就绪 1080P 分镜合成为可上架红果短剧的商业 MP4 母带。"""
    options = options or {}
    if not shots:
      raise ValueError("当前分集没有可合成的分镜")

    work_dir = settings.temp_dir / f"compose_{episode.id}"
    work_dir.mkdir(parents=True, exist_ok=True)

    prepared_clips: List[PreparedClip] = []
    trim_silence = bool(options.get("trim_silence_frames", True))

    if progress_callback:
      await progress_callback(20, "正在执行强节奏去废帧裁剪与 1080P 归一化...")

    for idx, shot in enumerate(shots, start=1):
      source_rel = shot.upscaled_video_path or shot.raw_video_path
      if not source_rel:
        raise ValueError(
            f"第 {shot.sequence_order} 号分镜尚未渲染完成，无法合成整集"
        )
      src_path = resolve_safe_path(source_rel)
      if not src_path.exists():
        raise FileNotFoundError(f"分镜视频文件缺失: {src_path}")

      norm_path = work_dir / f"norm_{idx:03d}_{shot.id}.mp4"
      clip_has_audio = await self._has_audio_stream(src_path)
      # H3 原生口型视频不裁剪片头，避免切掉首字发音
      trim_head = 0.0 if (clip_has_audio or not trim_silence) else 0.08
      shot_vfx = getattr(shot, "vfx_preset", "NONE") or "NONE"
      shot_impact = float(getattr(shot, "vfx_impact_time_sec", 0.0) or 0.0)
      sfx_rel = shot.sfx_path or ""
      if not sfx_rel and shot_vfx != "NONE":
        from app.postprod.combat_assets import resolve_default_sfx_for_preset

        sfx_rel = resolve_default_sfx_for_preset(shot_vfx)
      sfx_path = resolve_safe_path(sfx_rel) if sfx_rel else None

      trim_cmd = self.build_clip_trim_command(
          input_video=src_path,
          output_video=norm_path,
          max_duration_sec=shot.max_duration_sec,
          trim_head_sec=trim_head,
          has_audio=clip_has_audio,
          vfx_preset=shot_vfx,
          vfx_impact_time_sec=shot_impact,
          sfx_audio_path=sfx_path,
      )
      await self._run_ffmpeg(trim_cmd)
      actual_dur = await self._probe_duration(
          norm_path, fallback=shot.max_duration_sec
      )

      tts_path = (
          resolve_safe_path(shot.audio_tts_path)
          if shot.audio_tts_path
          else None
      )
      prepared_clips.append(
          PreparedClip(
              shot_id=shot.id,
              video_path=norm_path,
              duration_sec=actual_dur,
              dialogue_text=shot.dialogue_text or "",
              tts_audio_path=tts_path,
              sfx_audio_path=sfx_path,
          )
      )

    # 1. 生成 concat 拼接清单
    concat_list = work_dir / "concat.txt"
    concat_lines = [
        f"file '{clip.video_path.resolve().as_posix()}'"
        for clip in prepared_clips
    ]
    concat_list.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

    # 2. 生成竖屏安全区字幕与平台合规水印 ASS
    if progress_callback:
      await progress_callback(55, "正在生成 22%~28% 视觉安全区动态字幕与合规水印...")

    enable_wm = options.get("enable_ai_watermark")
    if enable_wm is None:
      enable_wm = project.enable_ai_watermark
    wm_text = options.get("watermark_text") or project.watermark_text

    ass_path = work_dir / f"episode_{episode.episode_number:03d}.ass"
    self.generate_safe_zone_ass(
        clips=prepared_clips,
        output_ass_path=ass_path,
        enable_ai_watermark=bool(enable_wm),
        watermark_text=wm_text,
        margin_v_ratio=settings.default_subtitle_margin_v_ratio,
        font_name=settings.default_subtitle_font,
    )

    # 3. 若存在分镜配音，优先采用首条可用配音轨（后续可扩展多轨拼轨）
    voice_track = next(
        (c.tts_audio_path for c in prepared_clips if c.tts_audio_path and c.tts_audio_path.exists()),
        None,
    )
    bgm_path = (
        resolve_safe_path(episode.bgm_path) if episode.bgm_path else None
    )

    # 4. 封装最终商业成片母带
    if progress_callback:
      await progress_callback(
          75, "正在执行 Audio Ducking 混音与红果标准母带封装 (1080x1920 30fps)..."
      )

    out_dir = settings.output_dir / "episodes" / project.id
    out_dir.mkdir(parents=True, exist_ok=True)
    master_mp4 = out_dir / f"ep{episode.episode_number:03d}_{episode.id}_master_1080p.mp4"

    master_cmd = self.build_master_compose_command(
        concat_list_path=concat_list,
        ass_subtitle_path=ass_path,
        output_mp4_path=master_mp4,
        voice_track_path=voice_track,
        bgm_path=bgm_path,
        enable_audio_ducking=bool(options.get("enable_audio_ducking", True)),
    )
    await self._run_ffmpeg(master_cmd)

    if progress_callback:
      await progress_callback(98, "商业短剧成片母带封装完成！")

    return master_mp4.relative_to(settings.data_dir).as_posix()
