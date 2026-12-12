"""通用多风格 Skill 动态加载器（SkillLoader）。

职责：
1. 动态读取并复用外部成熟短剧 Skill 仓库（Toonflow-app 原生 skills/teams、
   manju-laoli-skill、以及用户自定义扩展目录 backend/skills/），绝不重复造轮子；
2. 根据项目的题材风格（genre：写实古装 / 都市爱情 / 动漫二次元 / 玄幻修仙 / 悬疑等）
   自动路由对应的 Toonflow SOP 与画风锁，做到 100% 跨题材通用、零单剧硬编码；
3. 按生产阶段（extract_characters / director_storyboard / qc_review / portrait_prompt）
   精准装配对应的真实 Skill 文本并控制上下文字符预算。
"""

from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# 工作区根目录（d:\workplace\AIDdramaVideo）
WORKSPACE_ROOT = Path(__file__).resolve().parents[3]
TOONFLOW_SKILLS_ROOT = (
    WORKSPACE_ROOT / "third_party" / "Toonflow-app" / "packages" / "skills"
)
TOONFLOW_TEAMS_ROOT = (
    WORKSPACE_ROOT / "third_party" / "Toonflow-app" / "packages" / "teams"
)
LAOLI_SKILLS_ROOT = WORKSPACE_ROOT / "third_party" / "manju-laoli-skill"
DRAMA_SKILLS_ROOT = WORKSPACE_ROOT / "third_party" / "drama-skills"
CUSTOM_SKILLS_ROOT = WORKSPACE_ROOT / "backend" / "skills"

# 打斗/法术/高燃动作关键词（用于自动触发武戏与特效 Skill 注入）
COMBAT_SIGNAL_KEYWORDS = (
    "打斗", "交手", "挥剑", "剑气", "刀光", "出拳", "格挡", "反杀", "重击",
    "大招", "终结技", "剑阵", "法阵", "法相", "法术", "对轰", "爆裂", "冲击波",
    "突围", "厮杀", "血战", "激战", "搏杀", "暗杀", "枪战", "斩击", "轰飞",
)


# 专项情节 Skill 按需触发信号词映射（避免无关情节占用 Token）
PLOT_SKILL_SIGNALS: Dict[str, tuple[str, ...]] = {
    "transform-and-forms.md": (
        "变身", "妖化", "魔化", "兽化", "法相", "显圣", "铠甲合体",
        "化形", "真身", "黑翼", "九尾", "易容", "形态",
    ),
    "drama-life-events.md": (
        "怀孕", "有孕", "身孕", "显怀", "孕期", "产检", "诊脉", "生产",
        "分娩", "产房", "流产", "验孕", "扇巴掌", "耳光", "巴掌", "急救",
    ),
    "timejump-and-flashback.md": (
        "回忆", "十年前", "十年后", "数年后", "多年后", "长大后", "童年",
        "少年时", "幼年", "重生", "穿越", "前世", "回到过去",
    ),
}


def detect_combat_scene(text: str) -> bool:
  """检测小说片段或分镜文本是否包含显著打斗/特效信号词。"""
  raw = (text or "").strip()
  if not raw:
    return False
  hits = sum(1 for kw in COMBAT_SIGNAL_KEYWORDS if kw in raw)
  return hits >= 2 or any(
      strong in raw for strong in ("大招", "剑阵", "法相", "对轰", "激战", "厮杀")
  )


def detect_plot_skill_files(text: str) -> List[str]:
  """根据小说原文自动识别需要按需挂载的专项情节 Skill 文件名列表。"""
  raw = (text or "").strip()
  if not raw:
    return []
  matched: List[str] = []
  for filename, keywords in PLOT_SKILL_SIGNALS.items():
    if any(kw in raw for kw in keywords):
      matched.append(filename)
  return matched


@dataclass
class SkillProfile:
  """按题材解析出的风格配置与视觉锁。"""

  style_key: str
  display_name: str
  visual_style_lock: str
  portrait_style_prompt: str
  negative_style_prompt: str
  toonflow_sop_relpaths: List[str]
  laoli_extra_relpaths: List[str]


# 多风格通用配置表（可扩展，不写死任何具体剧名或角色名）
STYLE_PROFILES: Dict[str, SkillProfile] = {
    "anime_2d": SkillProfile(
        style_key="anime_2d",
        display_name="二次元动漫 / AI 漫剧",
        visual_style_lock=(
            "高精日系/国风 2D 赛璐璐动画质感，线条清晰利落、角色五官与发色稳定、"
            "光影层次丰富，严禁真人照片风或粗糙 3D 穿模感。"
        ),
        portrait_style_prompt=(
            "high quality 2D anime character design sheet, clean cel-shading, "
            "vibrant cinematic lighting, consistent facial features, crisp lineart, "
            "vertical 9:16 portrait, plain studio background"
        ),
        negative_style_prompt=(
            "photorealistic, live action, 3d render, plastic doll, blurry, "
            "deformed hands, extra fingers, text, watermark, subtitles"
        ),
        toonflow_sop_relpaths=[
            "workflow/references/sop/shortDrama/aiComicDrama.md",
            "workflow/references/sop/shortDrama/motionComic.md",
        ],
        laoli_extra_relpaths=[
            "sd-combat-engine/SKILL.md",
            "sd-combat-engine/references/vfx-rendering-mandate.md",
        ],
    ),
    "modern_romance": SkillProfile(
        style_key="modern_romance",
        display_name="现代都市 / 甜宠爱情 / 逆袭",
        visual_style_lock=(
            "现代都市电影级真人实拍质感，35mm 电影镜头浅景深、自然通透肤质与"
            "细腻情感光影，严禁塑料磨皮或 3D 假人感。"
        ),
        portrait_style_prompt=(
            "35mm cinema still portrait of a modern Chinese drama lead actor, "
            "natural skin texture, soft cinematic studio lighting, shallow depth of field, "
            "vertical 9:16 framing, clean neutral background"
        ),
        negative_style_prompt=(
            "3d cgi, cartoon, anime, plastic skin, doll face, deformed hands, "
            "extra fingers, text, watermark, subtitles"
        ),
        toonflow_sop_relpaths=[
            "workflow/references/sop/shortDrama/portraitDrama.md",
            "workflow/references/sop/shortDrama/episodicSitcom.md",
        ],
        laoli_extra_relpaths=[],
    ),
    "fantasy_xianxia": SkillProfile(
        style_key="fantasy_xianxia",
        display_name="玄幻修仙 / 东方奇幻",
        visual_style_lock=(
            "高质感东方玄幻影视大片实拍质感，服饰纹样精致、法术与环境氛围光影协调、"
            "真实皮肤质感与电影级调色，严禁廉价塑料特效或 3D 假人感。"
        ),
        portrait_style_prompt=(
            "cinematic Chinese xianxia fantasy drama character portrait, 35mm film grain, "
            "intricate traditional fantasy costume, dramatic rim lighting, "
            "vertical 9:16 framing, clean dark studio background"
        ),
        negative_style_prompt=(
            "cheap cgi, plastic doll, lowres, deformed hands, extra fingers, "
            "text, watermark, subtitles"
        ),
        toonflow_sop_relpaths=[
            "workflow/references/sop/shortDrama/portraitDrama.md",
        ],
        laoli_extra_relpaths=[
            "sd-xuanhuan-engine/SKILL.md",
            "sd-combat-engine/references/vfx-rendering-mandate.md",
        ],
    ),
    "realistic_historical": SkillProfile(
        style_key="realistic_historical",
        display_name="写实古装 / 权谋 / 武侠",
        visual_style_lock=(
            "真实古装影视剧 35mm 电影实拍质感，真实皮肤纹理、自然布料褶皱与戏剧侧逆光，"
            "严禁 3D 建模或塑料假人感。"
        ),
        portrait_style_prompt=(
            "35mm live-action Chinese historical drama character portrait, "
            "authentic period costume and hairstyle, natural skin texture, "
            "cinematic chiaroscuro lighting, vertical 9:16 framing, neutral studio background"
        ),
        negative_style_prompt=(
            "3d render, cgi mannequin, cartoon, anime, modern clothes, "
            "deformed hands, extra fingers, text, watermark, subtitles"
        ),
        toonflow_sop_relpaths=[
            "workflow/references/sop/shortDrama/portraitDrama.md",
        ],
        laoli_extra_relpaths=[
            "sd-real-engine/SKILL.md",
            "sd-combat-engine/references/combat-rhythm-and-load-guardrails.md",
        ],
    ),
}


def resolve_style_profile(genre: str) -> SkillProfile:
  """根据项目题材字符串（支持中英文关键词）自动匹配通用风格配置。"""
  g = (genre or "").strip().lower()
  if any(k in g for k in ("动漫", "二次元", "漫剧", "漫画", "anime", "comic", "2d")):
    return STYLE_PROFILES["anime_2d"]
  if any(k in g for k in ("玄幻", "修仙", "仙侠", "奇幻", "魔法", "fantasy", "xianxia")):
    return STYLE_PROFILES["fantasy_xianxia"]
  if any(k in g for k in ("古装", "历史", "宫廷", "武侠", "权谋", "大明", "三国", "historical")):
    return STYLE_PROFILES["realistic_historical"]
  return STYLE_PROFILES["modern_romance"]


def _read_skill_excerpt(path: Path, max_chars: int = 2200) -> Optional[str]:
  """安全只读截取外部 Skill Markdown 文档的精华部分。"""
  if not path.exists() or not path.is_file():
    return None
  try:
    text = path.read_text(encoding="utf-8", errors="ignore").strip()
  except OSError as exc:
    logger.warning("读取 Skill 文件失败 (%s): %s", path, exc)
    return None
  if not text:
    return None
  if len(text) > max_chars:
    text = text[:max_chars].rstrip() + "\n...(后续细则省略)"
  return text


def list_discovered_skills() -> Dict[str, List[str]]:
  """盘点当前工作区中可供动态挂载的外部与自定义 Skill 清单。"""
  discovered: Dict[str, List[str]] = {
      "toonflow_skills": [],
      "toonflow_teams": [],
      "manju_laoli_skills": [],
      "drama_skills": [],
      "custom_skills": [],
  }
  for key, root in (
      ("toonflow_skills", TOONFLOW_SKILLS_ROOT),
      ("toonflow_teams", TOONFLOW_TEAMS_ROOT),
      ("manju_laoli_skills", LAOLI_SKILLS_ROOT),
      ("drama_skills", DRAMA_SKILLS_ROOT),
      ("custom_skills", CUSTOM_SKILLS_ROOT),
  ):
    if root.exists():
      for md in sorted(root.rglob("*.md")):
        if "node_modules" in md.parts:
          continue
        discovered[key].append(md.relative_to(root).as_posix())
  return discovered


def assemble_stage_skills(
    stage: str,
    genre: str = "",
    *,
    is_combat: bool = False,
    story_text: str = "",
    max_total_chars: int = 12500,
) -> Dict[str, object]:
  """按生产阶段与项目题材动态装配外部成熟 Skill 内容。

  Args:
    stage: 阶段名，支持 `extract_characters` | `director_storyboard` | `qc_review`。
    genre: 短剧题材风格（如 都市爱情 / 古装权谋 / 二次元动漫 / 玄幻修仙）。
    max_total_chars: 注入系统提示词的总字符预算，避免撑爆上下文窗口。

  Returns:
    包含 `style_profile`、`loaded_files`（实际命中的 Skill 相对路径列表）与
    `combined_markdown`（拼装后的完整 Skill 规则正文）的字典。
  """
  profile = resolve_style_profile(genre)
  candidates: List[tuple[str, Path, int]] = []

  if stage == "extract_characters":
    candidates.extend([
        (
            "manju-laoli/sd-asset-engine",
            LAOLI_SKILLS_ROOT / "sd-asset-engine" / "SKILL.md",
            2200,
        ),
        (
            "manju-laoli/three-list-extraction",
            LAOLI_SKILLS_ROOT
            / "sd-asset-engine"
            / "references"
            / "three-list-extraction.md",
            1800,
        ),
        (
            "toonflow/v118workflow/baseAssets",
            TOONFLOW_SKILLS_ROOT
            / "v118workflow"
            / "references"
            / "baseAssets.md",
            2000,
        ),
        (
            "toonflow/v118workflow/deriveAssets",
            TOONFLOW_SKILLS_ROOT
            / "v118workflow"
            / "references"
            / "deriveAssets.md",
            1500,
        ),
    ])
  elif stage == "director_storyboard":
    candidates.extend([
        (
            "toonflow/storyboardTeam/director",
            TOONFLOW_TEAMS_ROOT / "storyboardTeam" / "members" / "director.md",
            1800,
        ),
        (
            "toonflow/storyboardTeam/continuity",
            TOONFLOW_TEAMS_ROOT
            / "storyboardTeam"
            / "knowledge"
            / "continuity.md",
            1600,
        ),
        (
            "manju-laoli/sd-storyboard-engine",
            LAOLI_SKILLS_ROOT / "sd-storyboard-engine" / "SKILL.md",
            1800,
        ),
        (
            "manju-laoli/segment-continuity-strategy",
            LAOLI_SKILLS_ROOT
            / "sd-feed-engine"
            / "references"
            / "segment-continuity-strategy.md",
            1500,
        ),
    ])
    for rel in profile.toonflow_sop_relpaths[:1]:
      candidates.append(
          (f"toonflow/{rel}", TOONFLOW_SKILLS_ROOT / rel, 1600)
      )
    for rel in profile.laoli_extra_relpaths[:2]:
      candidates.append(
          (f"manju-laoli/{rel}", LAOLI_SKILLS_ROOT / rel, 1400)
      )
    # 命中高燃打斗/法术戏时，动态注入武戏八阶段运镜与冲击帧/战斗负面词规范
    if is_combat:
      candidates.extend([
          (
              "manju-laoli/wenxi-wuxi-storyboard-logic",
              LAOLI_SKILLS_ROOT
              / "short-drama-director"
              / "references"
              / "wenxi-wuxi-storyboard-logic.md",
              1600,
          ),
          (
              "manju-laoli/impact-frame-and-banlist",
              LAOLI_SKILLS_ROOT
              / "sd-combat-engine"
              / "references"
              / "impact-frame-and-banlist.md",
              1400,
          ),
      ])
  elif stage == "qc_review":
    candidates.extend([
        (
            "toonflow/storyboardTeam/reviewer",
            TOONFLOW_TEAMS_ROOT / "storyboardTeam" / "members" / "reviewer.md",
            2200,
        ),
        (
            "manju-laoli/sd-qc-engine",
            LAOLI_SKILLS_ROOT / "sd-qc-engine" / "SKILL.md",
            2400,
        ),
        (
            "manju-laoli/continuity-ledger",
            LAOLI_SKILLS_ROOT
            / "sd-qc-engine"
            / "references"
            / "continuity-ledger.md",
            1800,
        ),
    ])

  # 自动挂载 backend/skills/：内置专项情节 Skill 按剧情信号词按需路由，其余自定义 Skill 默认挂载
  if CUSTOM_SKILLS_ROOT.exists():
    matched_plot_files = set(detect_plot_skill_files(story_text))
    for custom_md in sorted(CUSTOM_SKILLS_ROOT.glob("*.md")):
      if custom_md.name in PLOT_SKILL_SIGNALS:
        if custom_md.name in matched_plot_files:
          candidates.append((f"plot-skill/{custom_md.name}", custom_md, 1600))
      else:
        candidates.append((f"custom/{custom_md.name}", custom_md, 1500))

  loaded_files: List[str] = []
  sections: List[str] = []
  used_chars = 0

  for label, path, budget in candidates:
    if used_chars >= max_total_chars:
      break
    remain = max_total_chars - used_chars
    excerpt = _read_skill_excerpt(path, max_chars=min(budget, remain))
    if not excerpt:
      continue
    loaded_files.append(label)
    sections.append(f"### [External Skill: {label}]\n{excerpt}")
    used_chars += len(excerpt)

  return {
      "style_profile": profile,
      "loaded_files": loaded_files,
      "combined_markdown": "\n\n".join(sections),
  }
