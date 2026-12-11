"""OpenAI 兼容本地网关（`/v1/models` & `/v1/chat/completions`）。

用途：
1. 让 Toonflow-app 原生语言模型配置直接填写 `http://127.0.0.1:8000/v1`，
   零第三方费用调用官方 `google-antigravity` SDK，并与用户的 OmniRoute 中转站并存；
2. 按请求的 `model` 名称自动挂载多风格外部 Skill（Toonflow + manju-laoli-skill），
   支持流式 SSE (`stream: true`) 与标准非流式 JSON 响应。
"""

import json
import logging
import time
from typing import Any, AsyncIterator, Dict, List, Optional
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agents.skill_loader import assemble_stage_skills

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["OpenAI Compatible Antigravity Gateway"])

LOCAL_MODELS = [
    {
        "id": "antigravity-general",
        "object": "model",
        "owned_by": "local-antigravity",
        "genre": "",
    },
    {
        "id": "antigravity-director-historical",
        "object": "model",
        "owned_by": "local-antigravity",
        "genre": "古装权谋",
    },
    {
        "id": "antigravity-director-modern",
        "object": "model",
        "owned_by": "local-antigravity",
        "genre": "都市爱情",
    },
    {
        "id": "antigravity-director-anime",
        "object": "model",
        "owned_by": "local-antigravity",
        "genre": "二次元动漫",
    },
]


def _guard_loopback_or_auth(request: Request) -> None:
  """安全防线：默认仅允许本机回环调用本地 Antigravity 网关，防止局域网未授权滥用。"""
  client_host = request.client.host if request.client else ""
  if client_host in ("127.0.0.1", "::1", "localhost", "testclient"):
    return
  raise HTTPException(
      status_code=403,
      detail="安全拦截：/v1/chat/completions 仅允许本机回环访问",
  )


class ChatMessage(BaseModel):
  role: str
  content: Any


class ChatCompletionRequest(BaseModel):
  model: str = Field(default="antigravity-general")
  messages: List[ChatMessage]
  stream: bool = Field(default=False)
  temperature: Optional[float] = None


def _flatten_content(content: Any) -> str:
  if isinstance(content, str):
    return content
  if isinstance(content, list):
    parts = []
    for item in content:
      if isinstance(item, dict) and item.get("type") == "text":
        parts.append(str(item.get("text") or ""))
      elif isinstance(item, str):
        parts.append(item)
    return "\n".join(parts)
  return str(content or "")


def _compose_prompts(
    model_id: str, messages: List[ChatMessage]
) -> tuple[str, str]:
  """合并系统提示词（按模型自动附加外部 Skill）与对话上下文。"""
  sys_parts: List[str] = []
  conv_parts: List[str] = []

  model_meta = next((m for m in LOCAL_MODELS if m["id"] == model_id), None)
  if model_meta and model_meta["genre"]:
    bundle = assemble_stage_skills(
        "director_storyboard", model_meta["genre"], max_total_chars=6000
    )
    if bundle["combined_markdown"]:
      sys_parts.append(
          f"【自动挂载的多风格短剧 Skill ({model_meta['genre']})】\n{bundle['combined_markdown']}"
      )

  for msg in messages:
    text = _flatten_content(msg.content).strip()
    if not text:
      continue
    if msg.role == "system":
      sys_parts.append(text)
    elif msg.role == "assistant":
      conv_parts.append(f"Assistant: {text}")
    else:
      conv_parts.append(f"User: {text}")

  system_instructions = "\n\n".join(sys_parts) or "你是一位专业的 AI 短剧创作与工程助手。"
  user_prompt = "\n\n".join(conv_parts) or "你好"
  return system_instructions, user_prompt


@router.get("/models", summary="OpenAI 兼容模型列表（供 Toonflow 语言模型自动拉取）")
def list_openai_models(request: Request) -> dict:
  _guard_loopback_or_auth(request)
  now = int(time.time())
  return {
      "object": "list",
      "data": [
          {
              "id": m["id"],
              "object": "model",
              "created": now,
              "owned_by": m["owned_by"],
          }
          for m in LOCAL_MODELS
      ],
  }


@router.post("/chat/completions", summary="OpenAI 兼容对话补全（驱动官方 google-antigravity）")
async def create_chat_completion(
    body: ChatCompletionRequest, request: Request
):
  _guard_loopback_or_auth(request)
  try:
    from google.antigravity import Agent, LocalAgentConfig
  except ImportError as exc:
    raise HTTPException(
        status_code=503,
        detail="未安装官方 google-antigravity SDK，请执行 pip install google-antigravity",
    ) from exc

  system_instructions, user_prompt = _compose_prompts(body.model, body.messages)
  completion_id = f"chatcmpl-{uuid.uuid4().hex[:20]}"
  created_ts = int(time.time())
  config = LocalAgentConfig(system_instructions=system_instructions)

  if body.stream:
    async def sse_stream() -> AsyncIterator[str]:
      try:
        async with Agent(config) as agent:
          resp = await agent.chat(user_prompt)
          async for token in resp:
            chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created_ts,
                "model": body.model,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": str(token)},
                        "finish_reason": None,
                    }
                ],
            }
            yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
      except Exception as exc:
        logger.exception("Antigravity /v1 流式补全异常: %s", exc)
        err_chunk = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created_ts,
            "model": body.model,
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": f"\n[本地网关错误: {exc}]"},
                    "finish_reason": "stop",
                }
            ],
        }
        yield f"data: {json.dumps(err_chunk, ensure_ascii=False)}\n\n"
      finally:
        done_chunk = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created_ts,
            "model": body.model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        yield f"data: {json.dumps(done_chunk, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(sse_stream(), media_type="text/event-stream")

  chunks: List[str] = []
  async with Agent(config) as agent:
    resp = await agent.chat(user_prompt)
    async for token in resp:
      chunks.append(str(token))

  full_text = "".join(chunks)
  return {
      "id": completion_id,
      "object": "chat.completion",
      "created": created_ts,
      "model": body.model,
      "choices": [
          {
              "index": 0,
              "message": {"role": "assistant", "content": full_text},
              "finish_reason": "stop",
          }
      ],
      "usage": {
          "prompt_tokens": len(user_prompt),
          "completion_tokens": len(full_text),
          "total_tokens": len(user_prompt) + len(full_text),
      },
  }
