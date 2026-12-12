"""角色多年龄段换演员/多服装变体 + 纯本地打斗特效管线单元测试。"""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

from app.agents.continuity_ledger import (
    default_ledger,
    format_ledger_for_prompt,
    update_ledger_after_episode,
)
from app.agents.novel_director import normalize_director_shots
from app.agents.skill_loader import (
    assemble_stage_skills,
    detect_combat_scene,
    list_discovered_skills,
)
from app.models import ActorAsset, ProjectActorCast
from app.postprod.ffmpeg_composer import CommercialFFmpegComposer


def test_character_multi_age_different_actors_and_multi_outfits() -> None:
  """验证同一角色可跨年龄段绑定不同演员，并配置多套服装造型，共享逻辑角色身份。"""
  with TestClient(app) as client:
    _run_character_variant_assertions(client)


def _run_character_variant_assertions(client: TestClient) -> None:
  # 1. 创建少年演员与青年演员
  young_actor = client.post(
      "/api/actors",
      json={
          "stage_name": "少年林渊演员",
          "gender": "male",
          "age_range": "10-12岁",
          "base_prompt": "12-year-old boy, clear eyes",
          "tts_voice_id": "voice_boy_01",
      },
  )
  assert young_actor.status_code == 201
  adult_actor = client.post(
      "/api/actors",
      json={
          "stage_name": "青年林渊演员",
          "gender": "male",
          "age_range": "22-26岁",
          "base_prompt": "24-year-old young swordsman, sharp jawline",
          "tts_voice_id": "voice_adult_01",
      },
  )
  assert adult_actor.status_code == 201

  proj = client.post(
      "/api/projects", json={"title": "剑尊十年", "genre": "玄幻修仙"}
  )
  assert proj.status_code == 201
  pid = proj.json()["id"]

  # 2. 为同一角色「林渊」绑定：少年-粗布（少年演员）、青年-宗门白袍（青年演员）、青年-战损玄甲（青年演员）
  c1 = client.post(
      f"/api/projects/{pid}/casts",
      json={
          "actor_id": young_actor.json()["id"],
          "role_name": "林渊",
          "age_stage": "少年",
          "outfit_name": "粗布麻衣",
          "outfit_override_prompt": "worn grey linen robe",
          "is_lead": True,
      },
  )
  assert c1.status_code == 201
  c2 = client.post(
      f"/api/projects/{pid}/casts",
      json={
          "actor_id": adult_actor.json()["id"],
          "role_name": "林渊",
          "age_stage": "青年",
          "outfit_name": "宗门白袍",
          "outfit_override_prompt": "white Taoist sword robe with silver trim",
          "is_lead": True,
      },
  )
  assert c2.status_code == 201
  c3 = client.post(
      f"/api/projects/{pid}/casts",
      json={
          "actor_id": adult_actor.json()["id"],
          "role_name": "林渊",
          "age_stage": "青年",
          "outfit_name": "战损玄甲",
          "outfit_override_prompt": "cracked black armor with bloodstains",
          "voice_override_id": "voice_adult_hoarse",
          "is_lead": True,
      },
  )
  assert c3.status_code == 201

  # 三条变体必须归属同一个逻辑角色 ID
  assert c1.json()["character_id"] is not None
  assert c1.json()["character_id"] == c2.json()["character_id"]
  assert c2.json()["character_id"] == c3.json()["character_id"]

  # 重复同一 (role_name, age_stage, outfit_name) 应被 409 拦截
  dup = client.post(
      f"/api/projects/{pid}/casts",
      json={
          "actor_id": adult_actor.json()["id"],
          "role_name": "林渊",
          "age_stage": "青年",
          "outfit_name": "战损玄甲",
      },
  )
  assert dup.status_code == 409

  # 查询逻辑角色聚合接口应返回 1 个逻辑角色下挂载 3 个造型变体
  chars_resp = client.get(f"/api/projects/{pid}/characters")
  assert chars_resp.status_code == 200
  chars = chars_resp.json()
  assert len(chars) == 1
  assert chars[0]["canonical_name"] == "林渊"
  assert len(chars[0]["variants"]) == 3


def test_continuity_ledger_tracks_age_and_outfit_transitions() -> None:
  """验证跨章连戏账本正确承接同角色的年龄段、服装与演员切换。"""
  ledger = default_ledger()
  updated = update_ledger_after_episode(
      ledger,
      episode_number=5,
      episode_title="十年出关",
      shots=[
          {
              "cast_id": "cast-adult-armor",
              "camera_preset": "DRAMATIC_ZOOM",
              "action_prompt": "青年林渊身披战损玄甲破关而出，剑气震碎石门",
              "dialogue_text": "十年之期已到！",
          }
      ],
      cast_id_to_info={
          "cast-adult-armor": {
              "role_name": "林渊",
              "age_stage": "青年",
              "outfit_name": "战损玄甲",
              "actor_stage_name": "青年林渊演员",
              "outfit": "破损黑甲，左肩带血",
          }
      },
  )
  md = format_ledger_for_prompt(updated)
  assert "阶段/形态=青年" in md
  assert "服装=战损玄甲" in md
  assert "演员=青年林渊演员" in md
  assert "战损带血" in md


def test_plot_skills_on_demand_routing_and_persistent_conditions() -> None:
  """验证变身/孕期合规/跨年龄转场三大情节 Skill 按需路由及持久状态累加与清理。"""
  from app.agents.skill_loader import detect_plot_skill_files

  # 普通日常戏不应误触发专项情节 Skill
  assert detect_plot_skill_files("两人坐在咖啡馆里讨论下周的项目方案") == []

  # 命中变身 + 怀孕 + 十年后回忆时按需精准挂载
  story = "十年前她身怀有孕在产房外苦等，十年后主角触发九尾妖化变身显圣"
  matched = detect_plot_skill_files(story)
  assert "transform-and-forms.md" in matched
  assert "drama-life-events.md" in matched
  assert "timejump-and-flashback.md" in matched

  bundle = assemble_stage_skills(
      "director_storyboard", "玄幻修仙", story_text=story
  )
  loaded = bundle["loaded_files"]
  assert "plot-skill/transform-and-forms.md" in loaded
  assert "plot-skill/drama-life-events.md" in loaded
  assert "plot-skill/timejump-and-flashback.md" in loaded

  # 连戏账本验证：孕晚期显怀跨集保留，分娩完成后自动清理
  ledger = default_ledger()
  ep1 = update_ledger_after_episode(
      ledger,
      episode_number=1,
      episode_title="临盆前夕",
      shots=[
          {
              "cast_id": "c-preg",
              "camera_preset": "MEDIUM_PUSH_IN",
              "action_prompt": "苏清雪孕晚期临盆在即，轻抚隆起明显的小腹，面色苍白虚弱",
              "dialogue_text": "",
          }
      ],
      cast_id_to_info={
          "c-preg": {
              "role_name": "苏清雪",
              "age_stage": "孕晚期",
              "outfit_name": "宽松棉裙",
              "actor_stage_name": "苏演员",
              "outfit": "宽松浅米色孕裙",
          }
      },
  )
  assert "孕晚期显怀" in ep1["character_states"]["苏清雪"]["persistent_conditions"]
  assert "中毒虚弱" in ep1["character_states"]["苏清雪"]["persistent_conditions"]

  ep2 = update_ledger_after_episode(
      ep1,
      episode_number=2,
      episode_title="母子平安",
      shots=[
          {
              "cast_id": "c-normal",
              "camera_preset": "CLOSEUP_PAN",
              "action_prompt": "苏清雪顺利产子后虚弱微笑，怀抱襁褓",
              "dialogue_text": "",
          }
      ],
      cast_id_to_info={
          "c-normal": {
              "role_name": "苏清雪",
              "age_stage": "青年",
              "outfit_name": "月子常服",
              "actor_stage_name": "苏演员",
              "outfit": "素雅月子家居服",
          }
      },
  )
  assert not any(
      "孕" in c for c in ep2["character_states"]["苏清雪"]["persistent_conditions"]
  )


def test_skill_loader_discovers_third_party_and_injects_combat_skills() -> None:
  """验证 third_party 下 drama-skills 与 manju-laoli-skill 均可发现且打斗戏自动挂载武戏规范。"""
  discovered = list_discovered_skills()
  assert len(discovered["manju_laoli_skills"]) > 0
  assert len(discovered["drama_skills"]) > 0

  assert detect_combat_scene("林渊施展万剑归宗大招，剑气与黑袍人法术对轰，冲击波震碎石柱")
  assert not detect_combat_scene("两人坐在茶馆里平静地喝茶聊天，回忆童年往事")

  bundle = assemble_stage_skills(
      "director_storyboard", "玄幻修仙", is_combat=True
  )
  loaded = bundle["loaded_files"]
  assert any("sd-xuanhuan-engine" in f for f in loaded)
  assert any("wenxi-wuxi-storyboard-logic" in f for f in loaded)
  assert any("impact-frame-and-banlist" in f for f in loaded)


def test_normalize_shots_matches_variants_secondary_and_vfx() -> None:
  """验证分镜规范化支持按年龄段+服装精准匹配变体，并解析同框对手与打斗 VFX 预设。"""
  a1 = ActorAsset(id="a1", stage_name="少年演员")
  a2 = ActorAsset(id="a2", stage_name="青年演员")
  a3 = ActorAsset(id="a3", stage_name="魔宗长老演员")

  c_boy = ProjectActorCast(
      id="c-boy",
      project_id="p1",
      actor_id="a1",
      role_name="林渊",
      age_stage="少年",
      outfit_name="粗布",
      is_default_variant=False,
      actor=a1,
  )
  c_adult = ProjectActorCast(
      id="c-adult",
      project_id="p1",
      actor_id="a2",
      role_name="林渊",
      age_stage="青年",
      outfit_name="战损玄甲",
      is_default_variant=True,
      actor=a2,
  )
  c_boss = ProjectActorCast(
      id="c-boss",
      project_id="p1",
      actor_id="a3",
      role_name="血煞长老",
      age_stage="默认",
      outfit_name="黑袍",
      is_default_variant=True,
      actor=a3,
  )

  normalized = normalize_director_shots(
      [
          {
              "role_name": "林渊",
              "age_stage": "青年",
              "outfit_name": "战损玄甲",
              "secondary_roles": ["血煞长老"],
              "render_engine": "COMFYUI_MINIMAX_H3",
              "vfx_preset": "ULTIMATE_FLASH",
              "vfx_impact_time_sec": 1.4,
              "action_prompt": "青年林渊一剑劈出青金剑气轰飞血煞长老",
              "dialogue_text": "破！",
              "max_duration_sec": 3.0,
          }
      ],
      [c_boy, c_adult, c_boss],
  )
  assert len(normalized) == 1
  shot = normalized[0]
  assert shot["cast_id"] == "c-adult"
  assert json.loads(shot["secondary_cast_ids_json"]) == ["c-boss"]
  assert shot["vfx_preset"] == "ULTIMATE_FLASH"
  assert shot["vfx_impact_time_sec"] == 1.4


def test_ffmpeg_combat_vfx_filter_presets() -> None:
  """验证纯本地 FFmpeg 四档打斗滤镜与安全白名单校验。"""
  composer = CommercialFFmpegComposer()
  assert composer.build_combat_vfx_filter("NONE", 3.0) == ""
  assert composer.build_combat_vfx_filter("INJECTED;rm -rf /", 3.0) == ""

  ultra = composer.build_combat_vfx_filter("ULTIMATE_FLASH", 3.0, 1.5)
  assert "hue=s=0" in ultra
  assert "sin(t*195)" in ultra

  cmd = composer.build_clip_trim_command(
      input_video=Path("in.mp4"),
      output_video=Path("out.mp4"),
      max_duration_sec=3.0,
      vfx_preset="IMPACT_HEAVY",
      vfx_impact_time_sec=1.2,
  )
  vf_idx = cmd.index("-vf")
  assert "unsharp=" in cmd[vf_idx + 1]


def test_combat_asset_library_and_sfx_impact_mixing() -> None:
  """验证本地 12 套 BVH 动作库、8 套商用打斗音效库及 FFmpeg 毫秒级卡点混音命令。"""
  from app.config import settings
  from scripts.generate_combat_assets import (
      generate_bvh_motions,
      generate_combat_sfx,
  )

  generate_bvh_motions(settings.asset_dir / "motions")
  generate_combat_sfx(settings.asset_dir / "sfx")

  with TestClient(app) as client:
    resp = client.get("/api/projects/assets/library")
    assert resp.status_code == 200
    lib = resp.json()
    assert len(lib["motions"]) >= 12
    assert len(lib["sfx"]) >= 8
    assert lib["preset_default_sfx"]["ULTIMATE_FLASH"].endswith(
        "sfx_ultimate_boom.wav"
    )

  boom_wav = settings.asset_dir / "sfx" / "sfx_ultimate_boom.wav"
  assert boom_wav.exists()

  composer = CommercialFFmpegComposer()
  cmd_with_sfx = composer.build_clip_trim_command(
      input_video=Path("in.mp4"),
      output_video=Path("out.mp4"),
      max_duration_sec=3.0,
      has_audio=True,
      vfx_preset="ULTIMATE_FLASH",
      vfx_impact_time_sec=1.5,
      sfx_audio_path=boom_wav,
  )
  fc_idx = cmd_with_sfx.index("-filter_complex")
  assert "adelay=1500|1500" in cmd_with_sfx[fc_idx + 1]
  assert "amix=inputs=2" in cmd_with_sfx[fc_idx + 1]
