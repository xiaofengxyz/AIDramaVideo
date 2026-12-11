"""基于官方 `google-antigravity` Python SDK + 动态 SkillLoader 的通用短剧编导审引擎。

核心设计原则：
1. 100% 跨题材通用（写实古装 / 现代都市爱情 / 二次元动漫 / 玄幻修仙等），零单剧硬编码；
2. 不重复造轮子：运行时通过 `skill_loader` 动态加载 `third_party/Toonflow-app` 与
   `third_party/manju-laoli-skill`（及 `backend/skills/` 自定义 Skill）的真实文档；
3. 覆盖全链路三大智能阶段：
   - 阶段 1：`extract_characters_with_antigravity`（小说 → 角色清单与定妆/换装提示词）
   - 阶段 2：`breakdown_novel_with_antigravity`（小说 + 角色 → 导演分镜表 + 首帧静图描述）
   - 阶段 3：`normalize_and_audit_shots`（通用质检门禁：口型隔离、3s 短句、跨景别防串脸）
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional

from app.agents.continuity_ledger import format_ledger_for_prompt
from app.agents.skill_loader import assemble_stage_skills, resolve_style_profile
from app.models import ActorAsset, ProjectActorCast

logger = logging.getLogger(__name__)

ALLOWED_ENGINES = {
    "BLENDER_EEVEE",
    "COMFYUI_MINIMAX_H3",
    "COMFYUI_WAN_I2V",
    "COMFYUI_LIVEPORTRAIT",
}
ALLOWED_CAMERAS = {
    "MEDIUM_PUSH_IN",
    "CLOSEUP_PAN",
    "DRAMATIC_ZOOM",
    "PULL_OUT_REVEAL",
}


def extract_json_array(raw_text: str) -> List[Dict[str, Any]]:
  """从 Agent 回复文本中稳健提取 JSON 数组（兼容 Markdown 代码块包裹）。"""
  cleaned = (raw_text or "").strip()
  fenced = re.search(r"```(?:json)?\s*(\[[\s\S]*?\])\s*```", cleaned, re.IGNORECASE)
  candidate = fenced.group(1) if fenced else cleaned
  if not candidate.startswith("["):
    start = candidate.find("[")
    end = candidate.rfind("]")
    if start != -1 and end > start:
      candidate = candidate[start : end + 1]
  parsed = json.loads(candidate)
  if not isinstance(parsed, list):
    raise ValueError("Antigravity 返回的结果不是合法 JSON 数组")
  return [item for item in parsed if isinstance(item, dict)]


def _build_character_extract_system_prompt(genre: str) -> tuple[str, List[str]]:
  """动态装配「小说抽角色」阶段的外部成熟 Skill 规则。"""
  bundle = assemble_stage_skills("extract_characters", genre)
  profile = bundle["style_profile"]
  loaded_files: List[str] = bundle["loaded_files"]
  external_md: str = bundle["combined_markdown"]

  system_prompt = (
      "你是一位资深商业短剧制片人与角色资产架构师，严格遵循下方动态挂载的行业成熟 Skill 规范。\n"
      f"当前项目题材风格：{profile.display_name}（画风锁：{profile.visual_style_lock}）。\n\n"
      "你的任务：从输入的小说文本中提取所有核心出场角色，输出可直接入库全局演员库（ActorAsset）"
      "与剧组选角表（ProjectActorCast）的标准 JSON 数组。\n\n"
      "输出格式铁律（只输出合法 JSON 数组，不要额外解释）：\n"
      "每个元素必须包含：\n"
      "- `role_name`: string（小说中的角色名）\n"
      "- `gender`: \"male\" | \"female\" | \"unknown\"\n"
      "- `age_range`: string（如 \"20-25岁\"、\"10岁左右\"）\n"
      "- `is_lead`: boolean（是否主要角色）\n"
      "- `role_description`: string（简短人物小传与性格定位）\n"
      "- `base_prompt`: string（用于生成定妆照的通用长相/体型/发型/气质描述，若角色名含易触发"
      "动物/物体歧义的绰号，必须显式写明为人类性别与年龄特征）\n"
      "- `outfit_override_prompt`: string（本剧专属服装、配饰或战损造型描述）\n"
      "- `matched_actor_id`: string | null（若现有全局演员库中有合适复用演员则填其 ID，否则填 null）\n\n"
      f"=== 动态加载的外部成熟 Skill 规范 ===\n{external_md}"
  )
  return system_prompt, loaded_files


def _build_director_system_prompt(genre: str) -> tuple[str, List[str]]:
  """动态装配「导演拆镜」阶段的外部成熟 Skill + 本地硬件适配补丁。"""
  bundle = assemble_stage_skills("director_storyboard", genre)
  profile = bundle["style_profile"]
  loaded_files: List[str] = bundle["loaded_files"]
  external_md: str = bundle["combined_markdown"]

  system_prompt = (
      "你是一位精通竖屏商业短剧的资深编剧兼分镜导演，严格遵循下方动态加载的 Toonflow 与 "
      "manju-laoli-skill 成熟导演规范，并适配本地 8GB 消费级显卡渲染管线。\n"
      f"当前项目题材风格：{profile.display_name}（画风锁：{profile.visual_style_lock}）。\n\n"
      "本地视频模型硬件适配铁律（跨题材通用，违者一律 FAIL）：\n"
      "1. 【单正脸口型隔离铁律】：凡是有对白（`dialogue_text` 非空）的镜头，每镜只允许 **1 位角色"
      "说 1 句 ≤15 字纯对白**，且画面构图必须只给说话人 1 张清晰正脸（其余同框角色必须为背影、"
      "侧后脑勺或低头闭眼），从物理构图上彻底杜绝多人同时张口抢戏。\n"
      "2. 【短句 3 秒防尾音铁律】：≤10 字的短台词或强动作爆发镜头，`max_duration_sec` 必须设为 "
      "`3.0`（防止长镜后半段模型自由发挥乱语）；11~15 字对白设为 `4.0~5.0`。\n"
      "3. 【克制尾帧接力铁律】：仅当**同景别连续动作**时才设 `chain_from_prev: true`；凡是跨景别"
      "切镜（中景↔特写）或正反打切换说话人，必须设 `chain_from_prev: false`（避免上一镜站位误差"
      "传染并确保能加载本镜角色锁脸定妆照或独立关键帧首图）。\n"
      "4. 【对白洁净与防歧义铁律】：`dialogue_text` 仅写纯台词，严禁包含角色名前缀、旁白或动作词；"
      "`action_prompt` 中若涉及带有动物/物品歧义的绰号，必须用具体人类外貌特征替代。\n"
      "5. 【输出格式】：只输出合法 JSON 数组，不要输出任何额外文字。每个元素包含：\n"
      "   - `role_name`: string（主说话人或主焦点角色名）\n"
      "   - `render_engine`: \"COMFYUI_MINIMAX_H3\" | \"BLENDER_EEVEE\" | \"COMFYUI_WAN_I2V\" | \"COMFYUI_LIVEPORTRAIT\"\n"
      "   - `is_golden_3s`: boolean\n"
      "   - `chain_from_prev`: boolean\n"
      "   - `dialogue_text`: string（纯对白 ≤15字；无台词填 \"\"）\n"
      "   - `action_prompt`: string（画面景别、人物动作、微表情、构图站位与环境音）\n"
      "   - `camera_preset`: \"MEDIUM_PUSH_IN\" | \"CLOSEUP_PAN\" | \"DRAMATIC_ZOOM\" | \"PULL_OUT_REVEAL\"\n"
      "   - `max_duration_sec`: number (2.0 ~ 5.0)\n\n"
      f"=== 动态加载的外部成熟 Skill 规范 ===\n{external_md}"
  )
  return system_prompt, loaded_files


async def extract_characters_with_antigravity(
    *,
    novel_text: str,
    genre: str = "",
    existing_actors: Optional[List[ActorAsset]] = None,
    continuity_ledger: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
  """调用官方 `google-antigravity` SDK + 外部资产 Skill 从任意小说提取角色清单。"""
  clean_novel = (novel_text or "").strip()
  if len(clean_novel) < 20:
    raise ValueError("小说原文过短，请至少输入 20 字以上内容")

  try:
    from google.antigravity import Agent, LocalAgentConfig
  except ImportError as exc:
    raise RuntimeError(
        "未安装官方 `google-antigravity` SDK，请执行: pip install google-antigravity"
    ) from exc

  system_prompt, loaded_skills = _build_character_extract_system_prompt(genre)
  actor_lines = []
  for a in existing_actors or []:
    actor_lines.append(
        f"- id={a.id} | 艺名={a.stage_name} | 性别={a.gender} | 年龄={a.age_range} | 人设={a.base_prompt[:60]}"
    )
  actor_pool_text = "\n".join(actor_lines) if actor_lines else "（全局演员库暂无可复用演员）"

  ledger_block = format_ledger_for_prompt(continuity_ledger)
  ledger_section = f"{ledger_block}\n\n" if ledger_block else ""
  user_prompt = (
      "请从以下小说原文中提取主要角色资产列表，并尽量从现有全局演员库匹配合适演员（无合适则 matched_actor_id 填 null）：\n\n"
      f"{ledger_section}"
      f"【现有全局演员库】\n{actor_pool_text}\n\n"
      f"【小说原文】\n{clean_novel[:7000]}\n\n"
      "请严格只返回 JSON 数组。"
  )

  config = LocalAgentConfig(system_instructions=system_prompt)
  chunks: List[str] = []
  async with Agent(config) as agent:
    response = await agent.chat(user_prompt)
    async for token in response:
      chunks.append(str(token))

  raw_chars = extract_json_array("".join(chunks))
  profile = resolve_style_profile(genre)
  normalized_chars: List[Dict[str, Any]] = []
  seen_names = set()

  for item in raw_chars:
    name = str(item.get("role_name") or "").strip()
    if not name or name in seen_names:
      continue
    seen_names.add(name)
    normalized_chars.append({
        "role_name": name[:100],
        "gender": str(item.get("gender") or "unknown").strip()[:20],
        "age_range": str(item.get("age_range") or "").strip()[:32],
        "is_lead": bool(item.get("is_lead", False)),
        "role_description": str(item.get("role_description") or "").strip(),
        "base_prompt": str(item.get("base_prompt") or "").strip(),
        "negative_prompt": profile.negative_style_prompt,
        "outfit_override_prompt": str(
            item.get("outfit_override_prompt") or ""
        ).strip(),
        "matched_actor_id": item.get("matched_actor_id") or None,
    })

  return {
      "style_key": profile.style_key,
      "loaded_skills": loaded_skills,
      "characters": normalized_chars,
  }


def normalize_director_shots(
    raw_shots: List[Dict[str, Any]],
    casts: List[ProjectActorCast],
    *,
    start_sequence: int = 1,
    prefer_h3_engine: str = "COMFYUI_MINIMAX_H3",
) -> List[Dict[str, Any]]:
  """通用分镜规范化与渲染前质检门禁（零单剧硬编码）。"""
  role_to_cast: Dict[str, str] = {}
  for c in casts:
    if c.role_name:
      role_to_cast[c.role_name.strip()] = c.id
    if c.actor and c.actor.stage_name:
      role_to_cast.setdefault(c.actor.stage_name.strip(), c.id)

  normalized: List[Dict[str, Any]] = []
  prev_camera: Optional[str] = None
  prev_cast_id: Optional[str] = None

  for idx, item in enumerate(raw_shots):
    seq = start_sequence + idx
    role_name = str(item.get("role_name") or "").strip()
    cast_id: Optional[str] = role_to_cast.get(role_name)
    action_prompt = str(item.get("action_prompt") or "").strip()
    dialogue_text = str(item.get("dialogue_text") or "").strip()

    # 通用质检门禁 1：剥离台词中的角色名前缀（如 "角色名：xxx" -> "xxx"）与引号
    dialogue_text = re.sub(
        r"^[^：:]{1,10}[：:]\s*", "", dialogue_text
    ).strip("“”\"' ")

    if not cast_id:
      haystack = f"{role_name} {action_prompt} {dialogue_text}"
      for name, cid in role_to_cast.items():
        if name and name in haystack:
          cast_id = cid
          break

    is_golden = bool(item.get("is_golden_3s", seq == 1))
    engine = str(item.get("render_engine") or "").strip().upper()
    if engine not in ALLOWED_ENGINES:
      engine = prefer_h3_engine if is_golden else "BLENDER_EEVEE"
    if is_golden and engine == "BLENDER_EEVEE":
      engine = prefer_h3_engine

    camera = str(item.get("camera_preset") or "MEDIUM_PUSH_IN").strip().upper()
    if camera not in ALLOWED_CAMERAS:
      camera = "DRAMATIC_ZOOM" if is_golden else "MEDIUM_PUSH_IN"

    # 通用质检门禁 2：跨景别切换或切换主说话人时自动抑制尾帧接力，防止上一镜站位误差污染人脸
    chain_from_prev = bool(item.get("chain_from_prev", False)) and seq > 1
    if chain_from_prev and prev_cast_id and cast_id and cast_id != prev_cast_id:
      if dialogue_text:
        chain_from_prev = False
    if chain_from_prev and prev_camera and camera != prev_camera and camera == "CLOSEUP_PAN":
      chain_from_prev = False

    # 通用质检门禁 3：≤10 字短对白上限收敛至 3.5 秒内，降低视频模型尾音幻觉概率
    try:
      duration = max(1.5, min(5.0, float(item.get("max_duration_sec") or 3.0)))
    except (TypeError, ValueError):
      duration = 3.0
    if 0 < len(dialogue_text) <= 10 and duration > 3.5:
      duration = 3.0

    if action_prompt and "no subtitles" not in action_prompt.lower():
      action_prompt = (
          f"{action_prompt} 纯净画面，无任何字幕、无文字（no subtitles, no text on screen）。"
      )

    normalized.append({
        "sequence_order": seq,
        "cast_id": cast_id,
        "render_engine": engine,
        "is_golden_3s": is_golden,
        "chain_from_prev": chain_from_prev,
        "dialogue_text": dialogue_text,
        "action_prompt": action_prompt,
        "camera_preset": camera,
        "max_duration_sec": duration,
    })
    prev_camera = camera
    prev_cast_id = cast_id

  return normalized


async def breakdown_novel_with_antigravity(
    *,
    novel_text: str,
    casts: List[ProjectActorCast],
    genre: str = "",
    target_shot_count: int = 8,
    prefer_h3_engine: str = "COMFYUI_MINIMAX_H3",
    start_sequence: int = 1,
    continuity_ledger: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
  """调用官方 `google-antigravity` SDK + 动态外部 Skill 将任意题材小说拆解为标准分镜。"""
  clean_novel = (novel_text or "").strip()
  if len(clean_novel) < 20:
    raise ValueError("小说原文过短，请至少输入 20 字以上剧情内容")

  try:
    from google.antigravity import Agent, LocalAgentConfig
  except ImportError as exc:
    raise RuntimeError(
        "未安装官方 `google-antigravity` SDK，请执行: pip install google-antigravity"
    ) from exc

  system_prompt, loaded_skills = _build_director_system_prompt(genre)
  logger.info(
      "导演拆镜已动态挂载 %d 个外部 Skill (genre=%s): %s",
      len(loaded_skills),
      genre or "default",
      loaded_skills,
  )

  cast_lines = []
  for i, c in enumerate(casts, start=1):
    actor_name = c.actor.stage_name if c.actor else "未绑定"
    outfit = c.outfit_override_prompt or (c.actor.base_prompt if c.actor else "")
    cast_lines.append(
        f"- <Picture {i}> 剧内角色名：{c.role_name}（演员：{actor_name}，造型：{outfit}）"
    )
  cast_summary = "\n".join(cast_lines) if cast_lines else "（当前剧组暂无预绑定角色）"

  ledger_block = format_ledger_for_prompt(continuity_ledger)
  ledger_section = f"{ledger_block}\n\n" if ledger_block else ""
  user_prompt = (
      f"请将以下小说片段拆解为约 {target_shot_count} 个强节奏竖屏短剧分镜"
      f"（高燃引擎优先使用 {prefer_h3_engine}）：\n\n"
      f"{ledger_section}"
      f"【本剧已签约演员名单】\n{cast_summary}\n\n"
      f"【小说原文】\n{clean_novel[:6000]}\n\n"
      "请严格只返回 JSON 数组。"
  )

  config = LocalAgentConfig(system_instructions=system_prompt)
  chunks: List[str] = []
  async with Agent(config) as agent:
    response = await agent.chat(user_prompt)
    async for token in response:
      chunks.append(str(token))

  full_reply = "".join(chunks)
  logger.info("Antigravity SDK 小说拆镜返回长度: %d 字符", len(full_reply))
  raw_shots = extract_json_array(full_reply)
  return normalize_director_shots(
      raw_shots,
      casts,
      start_sequence=start_sequence,
      prefer_h3_engine=prefer_h3_engine,
  )
