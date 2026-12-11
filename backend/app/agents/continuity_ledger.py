"""跨章连戏记忆账本（Continuity Ledger）通用服务。

职责：
1. 支持长篇小说按「单章节 / 分集」增量输入解析，彻底避免一次性塞入整本小说爆上下文；
2. 持久化维护三块结构化跨章记忆（挂在 `Project.continuity_ledger_json`）：
   - `rolling_summary`: 早期剧集压缩总梗概
   - `episode_summaries`: 最近 5 集的分集摘要列表（含集号、标题、核心剧情、出场角色）
   - `character_states`: 每个角色的实时状态（最新出场集、服饰/状态提示、最近动作线索）
   - `last_shot_anchor`: 上一集最后一镜的景别、动作、对白与尾帧锚点
3. 在解析第 N+1 章抽角色或拆镜时，自动格式化为紧凑 Markdown（≤1500 字）注入
   `google-antigravity` 上下文，确保跨 100 集也不换脸、不丢伤势、不断剧情。
"""

import json
from typing import Any, Dict, List, Optional

MAX_RECENT_EPISODES = 5


def default_ledger() -> Dict[str, Any]:
  """返回空的跨章连戏记忆账本结构。"""
  return {
      "rolling_summary": "",
      "episode_summaries": [],
      "character_states": {},
      "last_shot_anchor": {},
  }


def load_ledger(raw_json: Optional[str]) -> Dict[str, Any]:
  """安全反序列化数据库中的连戏账本 JSON。"""
  base = default_ledger()
  if not raw_json or not raw_json.strip():
    return base
  try:
    parsed = json.loads(raw_json)
    if not isinstance(parsed, dict):
      return base
  except json.JSONDecodeError:
    return base

  base["rolling_summary"] = str(parsed.get("rolling_summary") or "")
  eps = parsed.get("episode_summaries")
  base["episode_summaries"] = eps if isinstance(eps, list) else []
  chars = parsed.get("character_states")
  base["character_states"] = chars if isinstance(chars, dict) else {}
  anchor = parsed.get("last_shot_anchor")
  base["last_shot_anchor"] = anchor if isinstance(anchor, dict) else {}
  return base


def dump_ledger(ledger: Dict[str, Any]) -> str:
  """序列化连戏账本为 UTF-8 JSON 字符串。"""
  return json.dumps(ledger, ensure_ascii=False)


def format_ledger_for_prompt(ledger: Optional[Dict[str, Any]]) -> str:
  """将跨章连戏记忆账本格式化为紧凑的导演上下文块（≤1500 字）。"""
  if not ledger:
    return ""

  lines: List[str] = []
  rolling = str(ledger.get("rolling_summary") or "").strip()
  if rolling:
    lines.append(f"- 【早期剧情总梗概】：{rolling[:360]}")

  ep_list = ledger.get("episode_summaries") or []
  if ep_list:
    lines.append("- 【最近分集前情提要】：")
    for ep in ep_list[-MAX_RECENT_EPISODES:]:
      ep_no = ep.get("episode_number", "?")
      title = ep.get("title", "")
      summary = str(ep.get("summary") or "")[:160]
      lines.append(f"  * 第{ep_no}集《{title}》：{summary}")

  char_states = ledger.get("character_states") or {}
  if char_states:
    lines.append("- 【角色实时连戏状态（必须严格承接，严禁无故换装或伤势消失）】：")
    for role_name, st in list(char_states.items())[:12]:
      if isinstance(st, dict):
        outfit = st.get("outfit_or_status") or ""
        last_ep = st.get("last_episode", "?")
        clue = st.get("last_action_clue") or ""
        lines.append(
            f"  * {role_name}（最近出场：第{last_ep}集）：造型/状态={outfit[:60]}；最近动向={clue[:60]}"
        )
      else:
        lines.append(f"  * {role_name}：{str(st)[:100]}")

  anchor = ledger.get("last_shot_anchor") or {}
  if anchor:
    lines.append(
        f"- 【上集尾镜锚点（本集开头须自然衔接）】：第{anchor.get('episode_number', '?')}集末镜 | "
        f"主焦点={anchor.get('role_name', '未知')} | 景别={anchor.get('camera_preset', '')} | "
        f"结尾画面={str(anchor.get('action_prompt') or '')[:120]}"
    )

  if not lines:
    return ""
  return "【跨章连戏记忆账本（Continuity Ledger）】\n" + "\n".join(lines)


def update_ledger_after_episode(
    ledger: Dict[str, Any],
    *,
    episode_number: int,
    episode_title: str,
    shots: List[Dict[str, Any]],
    cast_id_to_info: Dict[str, Dict[str, str]],
    novel_excerpt: str = "",
) -> Dict[str, Any]:
  """根据刚解析入库的分镜列表滚动更新跨章连戏账本。"""
  updated = load_ledger(dump_ledger(ledger))
  if not shots:
    return updated

  # 1. 生成本集精简摘要（结合台词与首尾动作）
  dialogues = [
      str(s.get("dialogue_text") or "").strip()
      for s in shots
      if str(s.get("dialogue_text") or "").strip()
  ]
  first_act = str(shots[0].get("action_prompt") or "")[:65]
  last_act = str(shots[-1].get("action_prompt") or "")[:65]
  key_lines = " / ".join(dialogues[:3])
  ep_summary = f"开场：{first_act}；关键对白：{key_lines or '动作推进'}；结尾：{last_act}"
  if not ep_summary.strip() and novel_excerpt:
    ep_summary = novel_excerpt.strip()[:140]

  # 去重替换同集号记录
  ep_list: List[Dict[str, Any]] = [
      e
      for e in updated["episode_summaries"]
      if e.get("episode_number") != episode_number
  ]
  ep_list.append({
      "episode_number": episode_number,
      "title": episode_title,
      "shot_count": len(shots),
      "summary": ep_summary[:220],
  })
  ep_list.sort(key=lambda x: int(x.get("episode_number") or 0))

  # 超过最近 5 集时，把最早一集压缩进 rolling_summary，控制长期 Token 恒定
  while len(ep_list) > MAX_RECENT_EPISODES:
    oldest = ep_list.pop(0)
    snippet = f"第{oldest.get('episode_number')}集：{str(oldest.get('summary') or '')[:60]}；"
    updated["rolling_summary"] = (
        (updated["rolling_summary"] + snippet)[-400:]
    )
  updated["episode_summaries"] = ep_list

  # 2. 增量更新本集出场角色的实时连戏状态
  char_states = updated["character_states"]
  for s in shots:
    cid = s.get("cast_id")
    if cid and cid in cast_id_to_info:
      info = cast_id_to_info[cid]
      role_name = info["role_name"]
      char_states[role_name] = {
          "last_episode": episode_number,
          "outfit_or_status": info.get("outfit") or "延续前集造型",
          "last_action_clue": str(s.get("action_prompt") or "")[:80],
      }

  # 3. 更新上集尾镜锚点
  last_shot = shots[-1]
  last_cid = last_shot.get("cast_id")
  last_role = (
      cast_id_to_info[last_cid]["role_name"]
      if (last_cid and last_cid in cast_id_to_info)
      else ""
  )
  updated["last_shot_anchor"] = {
      "episode_number": episode_number,
      "role_name": last_role,
      "camera_preset": last_shot.get("camera_preset", ""),
      "action_prompt": str(last_shot.get("action_prompt") or "")[:160],
      "dialogue_text": str(last_shot.get("dialogue_text") or "")[:60],
  }
  return updated
