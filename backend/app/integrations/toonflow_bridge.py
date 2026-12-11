"""HBAI-Ltd/Toonflow-app 无限画布与分镜上游桥接模块。

严格对照 `third_party/Toonflow-app/apps/web/src/pages/workspace/panels/canvas/canvasFiles.ts`
与 `packages/nodes/*` 源码中的 `toonflowCanvas` 数据结构实现双向兼容：
1. 导入（Toonflow -> 本系统 4060 8GB 本地量产流水线）：
   - 校验 `{ toonflowCanvas: true, nodes: [...], edges: [...] }` 合法性；
   - 按画布连线拓扑 + (x, y) 坐标提取有序分镜节点；
   - 解析 Toonflow `promptModel` 富文本数组、`content`、`prompt`、`dialogue` 与参考图；
   - 自动匹配本剧 `ProjectActorCast` 角色名或全局艺名，自动绑定演员跨剧资产；
   - 按节点类型（`trumanMap` / `videoGenerationNode` / `textNode`）与黄金前3秒自动路由混合渲染引擎。
2. 导出（本系统 -> Toonflow 无限画布）：
   - 生成可直接放入 Toonflow 工作区打开的标准 `toonflowCanvas` JSON。
"""

from collections import defaultdict, deque
import re
from typing import Any, Dict, List, Optional, Tuple

from app.models import Episode, ProjectActorCast, Shot

# 可映射为短剧分镜的 Toonflow 节点类型集合
STORYBOARD_NODE_TYPES = {
    "videoGenerationNode",
    "imageGenerationNode",
    "textNode",
    "trumanMap",
    "audioGenerationNode",
    "videoNode",
}


def extract_text_from_prompt_model(prompt_model: Any) -> str:
  """解析 Toonflow 节点的 `data.promptModel` 二维富文本数组为纯文本提示词。"""
  if not isinstance(prompt_model, list):
    return ""
  lines: List[str] = []
  for row in prompt_model:
    if not isinstance(row, list):
      continue
    parts: List[str] = []
    for item in row:
      if not isinstance(item, dict):
        continue
      if isinstance(item.get("text"), str):
        parts.append(item["text"])
      elif isinstance(item.get("content"), str):
        parts.append(item["content"])
      elif isinstance(item.get("html"), str):
        # 去除 HTML 标签提取文本
        clean = re.sub(r"<[^>]+>", "", item["html"]).strip()
        if clean:
          parts.append(clean)
    line_text = "".join(parts).strip()
    if line_text:
      lines.append(line_text)
  return "\n".join(lines).strip()


def _extract_node_fields(node: Dict[str, Any]) -> Tuple[str, str, str, float]:
  """从单个 Toonflow 节点中抽取 `(label, action_prompt, dialogue_text, duration)`。"""
  data = node.get("data") if isinstance(node.get("data"), dict) else {}
  label = str(node.get("label") or data.get("label") or data.get("title") or "").strip()

  prompt_text = (
      extract_text_from_prompt_model(data.get("promptModel"))
      or str(data.get("prompt") or "")
      or str(data.get("markdown") or "")
      or str(data.get("content") or "")
      or str(data.get("text") or "")
  ).strip()

  dialogue = str(data.get("dialogue") or data.get("subtitle") or "").strip()
  # 若未显式拆分台词，尝试从文本中提取中文引号「…」或“…”内的首句台词
  if not dialogue and prompt_text:
    match = re.search(r"[“「\"]([^”」\"\n]{2,60})[”」\"]", prompt_text)
    if match:
      dialogue = match.group(1).strip()

  raw_dur = data.get("duration") or data.get("durationSec") or 2.8
  try:
    duration = max(1.5, min(3.5, float(raw_dur)))
  except (TypeError, ValueError):
    duration = 2.8

  return label, prompt_text or label, dialogue, duration


def _sort_canvas_nodes(
    nodes: List[Dict[str, Any]], edges: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
  """结合连线拓扑序与画布 (x, y) 坐标对分镜节点进行稳定排序。"""
  node_map = {str(n["id"]): n for n in nodes if isinstance(n, dict) and n.get("id")}
  indegree: Dict[str, int] = {nid: 0 for nid in node_map}
  adjacency: Dict[str, List[str]] = defaultdict(list)

  for edge in edges:
    if not isinstance(edge, dict):
      continue
    src = str(edge.get("source") or "")
    dst = str(edge.get("target") or "")
    if src in node_map and dst in node_map and src != dst:
      adjacency[src].append(dst)
      indegree[dst] += 1

  def _pos_key(nid: str) -> Tuple[float, float]:
    pos = node_map[nid].get("position") or {}
    return (float(pos.get("x", 0.0)), float(pos.get("y", 0.0)))

  ready = deque(sorted([nid for nid, deg in indegree.items() if deg == 0], key=_pos_key))
  ordered_ids: List[str] = []

  while ready:
    curr = ready.popleft()
    ordered_ids.append(curr)
    next_ready = []
    for nxt in adjacency[curr]:
      indegree[nxt] -= 1
      if indegree[nxt] == 0:
        next_ready.append(nxt)
    for nid in sorted(next_ready, key=_pos_key):
      ready.append(nid)

  # 若画布中存在环形连线，补充剩余节点
  if len(ordered_ids) < len(node_map):
    remaining = sorted(
        [nid for nid in node_map if nid not in set(ordered_ids)], key=_pos_key
    )
    ordered_ids.extend(remaining)

  return [node_map[nid] for nid in ordered_ids]


def _match_cast_id(
    text: str, casts: List[ProjectActorCast]
) -> Optional[str]:
  """根据分镜文本中的角色名或全局艺名自动匹配剧组选角 ID。"""
  if not text or not casts:
    return None
  for cast in casts:
    if cast.role_name and cast.role_name in text:
      return cast.id
  for cast in casts:
    if cast.actor and cast.actor.stage_name and cast.actor.stage_name in text:
      return cast.id
  return None


def parse_toonflow_canvas_to_shots(
    canvas_json: Dict[str, Any],
    casts: List[ProjectActorCast],
    start_sequence: int = 1,
) -> List[Dict[str, Any]]:
  """将 Toonflow 无限画布 JSON 解析为可直接入库的商业分镜字典列表。

  Args:
    canvas_json: 标准 Toonflow 画布 JSON（需包含 `toonflowCanvas: true`）。
    casts: 当前短剧项目的选角映射列表，用于自动绑定演员。
    start_sequence: 起始分镜序号。

  Returns:
    可直接构造 `Shot` ORM 对象的字段字典列表。

  Raises:
    ValueError: 当 JSON 不符合 `Toonflow-app` 画布格式规范时抛出。
  """
  if canvas_json.get("toonflowCanvas") is not True:
    raise ValueError("无效的 Toonflow 画布文件：缺少 `toonflowCanvas: true` 标识")
  raw_nodes = canvas_json.get("nodes")
  raw_edges = canvas_json.get("edges") or []
  if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
    raise ValueError("无效的 Toonflow 画布文件：`nodes` 与 `edges` 必须为数组")

  sorted_nodes = _sort_canvas_nodes(raw_nodes, raw_edges)
  candidate_nodes = [
      n
      for n in sorted_nodes
      if not n.get("type") or str(n.get("type")) in STORYBOARD_NODE_TYPES
  ]

  shots_payload: List[Dict[str, Any]] = []
  for idx, node in enumerate(candidate_nodes):
    seq = start_sequence + idx
    node_type = str(node.get("type") or "textNode")
    label, action_prompt, dialogue, duration = _extract_node_fields(node)
    if not action_prompt and not dialogue:
      continue

    is_golden_3s = seq == 1
    # 混合渲染引擎智能路由：
    # - 黄金前3秒或显式 videoGenerationNode -> 分支 B (Wan2.1 480P -> 超分 1080P)
    # - 音频口型节点 -> 分支 B (LivePortrait)
    # - trumanMap 3D 白模预演 / 常规对话文本节点 -> 分支 A (Blender 4.5 Eevee 1080P 直出)
    if is_golden_3s or node_type == "videoGenerationNode":
      engine = "COMFYUI_WAN_I2V"
    elif node_type == "audioGenerationNode":
      engine = "COMFYUI_LIVEPORTRAIT"
    else:
      engine = "BLENDER_EEVEE"

    matched_cast = _match_cast_id(f"{label} {action_prompt} {dialogue}", casts)
    shots_payload.append({
        "sequence_order": seq,
        "cast_id": matched_cast,
        "render_engine": engine,
        "is_golden_3s": is_golden_3s,
        "dialogue_text": dialogue,
        "action_prompt": action_prompt,
        "max_duration_sec": duration,
        "camera_preset": "DRAMATIC_ZOOM" if is_golden_3s else "MEDIUM_PUSH_IN",
    })

  return shots_payload


def export_episode_to_toonflow_canvas(
    episode: Episode, shots: List[Shot]
) -> Dict[str, Any]:
  """将本系统的分集与分镜反向导出为标准 `Toonflow-app` 无限画布 JSON。"""
  nodes: List[Dict[str, Any]] = []
  edges: List[Dict[str, Any]] = []

  ordered = sorted(shots, key=lambda s: s.sequence_order)
  for idx, shot in enumerate(ordered):
    node_id = f"shot_{shot.sequence_order:03d}_{shot.id[:8]}"
    node_type = (
        "videoGenerationNode"
        if shot.render_engine != "BLENDER_EEVEE"
        else "trumanMap"
    )
    role_prefix = (
        f"[{shot.cast.role_name}] " if shot.cast and shot.cast.role_name else ""
    )
    nodes.append({
        "id": node_id,
        "type": node_type,
        "position": {"x": idx * 420, "y": 120},
        "label": f"镜头 #{shot.sequence_order} {role_prefix}({shot.render_engine})",
        "data": {
            "prompt": shot.action_prompt,
            "dialogue": shot.dialogue_text,
            "duration": shot.max_duration_sec,
            "renderEngine": shot.render_engine,
            "isGolden3s": shot.is_golden_3s,
            "promptModel": [[{"type": "Text", "text": shot.action_prompt}]],
        },
    })
    if idx > 0:
      prev_id = nodes[idx - 1]["id"]
      edges.append({
          "id": f"edge_{prev_id}_{node_id}",
          "source": prev_id,
          "target": node_id,
      })

  return {
      "toonflowCanvas": True,
      "meta": {
          "exportedFrom": "AI Commercial Drama Studio",
          "episodeNumber": episode.episode_number,
          "episodeTitle": episode.title,
      },
      "nodes": nodes,
      "edges": edges,
      "viewport": {"x": 0, "y": 0, "zoom": 1},
  }
