"""将 MiniMax H3 480P 音画同步片段升格封装为红果 1080x1920 30fps 商业母带。"""

from pathlib import Path
import subprocess
import sys

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
  sys.path.insert(0, str(BACKEND_DIR))

from app.postprod.ffmpeg_composer import CommercialFFmpegComposer, PreparedClip


def main() -> None:
  src = (BACKEND_DIR / "data/outputs/shots/h3_smoke/h3_hahaha_daming_r2v_5s.mp4").resolve()
  ass_path = (BACKEND_DIR / "data/temp/h3_hahaha_daming_r2v_5s.ass").resolve()
  out_mp4 = (BACKEND_DIR / "data/outputs/episodes/h3_hahaha_daming_5s_hongguo_1080p_master.mp4").resolve()
  out_mp4.parent.mkdir(parents=True, exist_ok=True)

  composer = CommercialFFmpegComposer()
  composer.generate_safe_zone_ass(
      clips=[
          PreparedClip(
              shot_id="1",
              video_path=src,
              duration_sec=2.50,
              dialogue_text="交出腰牌，饶你不死！",
              tts_audio_path=None,
              sfx_audio_path=None,
          ),
          PreparedClip(
              shot_id="2",
              video_path=src,
              duration_sec=2.67,
              dialogue_text="别碰他，东西在我这里。",
              tts_audio_path=None,
              sfx_audio_path=None,
          ),
      ],
      output_ass_path=ass_path,
      enable_ai_watermark=True,
      watermark_text="内容由 AI 辅助生成",
      margin_v_ratio=0.25,
      font_name="Source Han Sans SC",
  )

  ass_esc = composer._escape_ffmpeg_filter_path(ass_path)
  fonts_esc = composer._escape_ffmpeg_filter_path(
      (BACKEND_DIR / "assets/fonts").resolve()
  )
  vf = (
      f"scale=1080:1920:flags=lanczos,cas=0.45,fps=30,"
      f"ass='{ass_esc}':fontsdir='{fonts_esc}',format=yuv420p"
  )
  cmd = [
      "ffmpeg",
      "-y",
      "-i",
      str(src),
      "-vf",
      vf,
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
      "-c:a",
      "aac",
      "-ar",
      "48000",
      "-b:a",
      "192k",
      "-movflags",
      "+faststart",
      str(out_mp4),
  ]
  subprocess.run(cmd, check=True)
  print("MASTER_READY:", out_mp4)
  probe = subprocess.check_output(
      [
          "ffprobe",
          "-v",
          "error",
          "-show_entries",
          "format=duration,size:stream=codec_type,codec_name,width,height,pix_fmt,r_frame_rate,sample_rate",
          "-of",
          "default=noprint_wrappers=1",
          str(out_mp4),
      ],
      text=True,
  )
  print(probe.strip())


if __name__ == "__main__":
  main()
