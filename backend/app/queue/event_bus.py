"""基于 asyncio 的 SSE 实时进度事件广播总线。

用于将单卡 FIFO 队列中的任务排队、显存清理、渲染进度、超分进度、
完成及异常状态实时推送给所有已连接的前端客户端。
"""

import asyncio
from datetime import datetime, timezone
import json
from typing import Any, AsyncGenerator, Dict, Set


class EventBus:
  """轻量级进程内发布/订阅事件总线。"""

  def __init__(self) -> None:
    self._subscribers: Set[asyncio.Queue[str]] = set()
    self._lock = asyncio.Lock()

  async def subscribe(self) -> AsyncGenerator[str, None]:
    """订阅事件流，供 FastAPI SSE StreamingResponse 使用。

    Yields:
      符合 Server-Sent Events (text/event-stream) 格式的数据块。
    """
    queue: asyncio.Queue[str] = asyncio.Queue(maxsize=200)
    async with self._lock:
      self._subscribers.add(queue)
    try:
      # 连接建立后立即发送握手事件
      yield self._format_sse("connected", {"message": "SSE 队列监控已连接"})
      while True:
        try:
          payload = await asyncio.wait_for(queue.get(), timeout=15.0)
          yield payload
        except asyncio.TimeoutError:
          # 心跳包防止代理或浏览器断开长连接
          yield ": keep-alive\n\n"
    finally:
      async with self._lock:
        self._subscribers.discard(queue)

  async def publish(self, event_type: str, data: Dict[str, Any]) -> None:
    """向所有活跃订阅者广播事件。

    Args:
      event_type: 事件名称（如 task_updated / vram_freed / shot_updated）。
      data: 事件载荷字典。
    """
    formatted = self._format_sse(event_type, data)
    async with self._lock:
      subscribers = list(self._subscribers)

    for queue in subscribers:
      try:
        queue.put_nowait(formatted)
      except asyncio.QueueFull:
        # 丢弃过慢消费者的最旧事件，避免阻塞队列主循环
        try:
          queue.get_nowait()
          queue.put_nowait(formatted)
        except asyncio.QueueEmpty:
          pass

  @staticmethod
  def _format_sse(event_type: str, data: Dict[str, Any]) -> str:
    """将事件封装为标准 SSE 报文。"""
    envelope = {
        "event": event_type,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }
    return f"event: {event_type}\ndata: {json.dumps(envelope, ensure_ascii=False)}\n\n"


event_bus = EventBus()
