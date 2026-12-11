"""多引擎商业化 TTS 批量配音服务（借鉴 OpenMontage TTS 多供应商架构）。

支持根据全局演员资产的 `tts_provider` + `tts_voice_id` 自动路由：
- `cosyvoice2`: 本地 CosyVoice2-0.5B HTTP 服务 (Apache-2.0 全栈商用)
- `fish_speech`: 本地/远程 Fish Speech API (兼容 OpenMontage fish_audio_tts)
- `kokoro` / `custom_commercial`: OpenAI `/v1/audio/speech` 兼容本地服务
"""

import logging
import os
from pathlib import Path
from typing import Dict, Optional

import httpx

from app.config import settings
from app.security import validate_service_url

logger = logging.getLogger(__name__)


class TTSService:
  """统一多引擎语音合成调度器。"""

  def __init__(self) -> None:
    self.cosyvoice_url = os.environ.get(
        "DRAMA_COSYVOICE_URL", "http://127.0.0.1:9880"
    )
    self.fish_speech_url = os.environ.get(
        "DRAMA_FISH_SPEECH_URL", "http://127.0.0.1:8080"
    )
    self.openai_tts_url = os.environ.get(
        "DRAMA_OPENAI_TTS_URL", "http://127.0.0.1:8880"
    )

  async def synthesize(
      self,
      *,
      text: str,
      provider: str,
      voice_id: str,
      output_path: Path,
  ) -> Path:
    """将单句台词合成为 48kHz 音频文件落盘。

    Args:
      text: 待合成的台词文本。
      provider: 语音引擎 (`cosyvoice2` / `fish_speech` / `kokoro` / `custom_commercial`)。
      voice_id: 演员专属音色 ID。
      output_path: 目标输出路径（`.wav`）。

    Returns:
      生成的音频文件绝对 Path。
    """
    clean_text = (text or "").strip()
    if not clean_text:
      raise ValueError("台词文本为空，跳过 TTS 合成")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    provider_key = (provider or "cosyvoice2").lower()

    if provider_key == "cosyvoice2":
      base = validate_service_url(self.cosyvoice_url)
      endpoint = f"{base}/tts"
      payload: Dict[str, str] = {
          "text": clean_text,
          "speaker": voice_id or "default",
      }
    elif provider_key == "fish_speech":
      base = validate_service_url(self.fish_speech_url)
      endpoint = f"{base}/v1/tts"
      payload = {
          "text": clean_text,
          "reference_id": voice_id or "",
          "format": "wav",
      }
    else:
      base = validate_service_url(self.openai_tts_url)
      endpoint = f"{base}/v1/audio/speech"
      payload = {
          "model": "kokoro",
          "input": clean_text,
          "voice": voice_id or "zf_xiaoxiao",
          "response_format": "wav",
      }

    logger.info("TTS 合成 [%s] -> %s", provider_key, endpoint)
    async with httpx.AsyncClient(timeout=120.0) as client:
      resp = await client.post(endpoint, json=payload)
      resp.raise_for_status()
      output_path.write_bytes(resp.content)
    return output_path


tts_service = TTSService()
