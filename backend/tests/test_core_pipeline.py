"""全链路商业化 AI 短剧生产系统核心单元测试套件。

覆盖以下关键验证点：
1. 安全性审计防线：路径穿越拦截、SSRF 拦截、CC-BY-NC 非商用版权拦截。
2. 全局跨剧演员库 CRUD 与资产包导出/导入。
3. 换装/改名不换脸（ProjectActorCast）及分镜渲染上下文自动注入。
4. 混合渲染路由（分支 A Blender 安全参数 / 分支 B ComfyUI 480P 与超分 1080P）。
5. 商业后期 FFmpeg 合成器（22%~28% 安全区 ASS 字幕、AI 水印、Audio Ducking、H.264/AAC 48kHz）。
6. 单镜头局部重抽（高优先级插队与版本号递增）。
"""

from pathlib import Path

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.postprod.ffmpeg_composer import CommercialFFmpegComposer, PreparedClip
from app.renderers.base import HybridRenderRouter, ShotRenderContext
from app.renderers.blender_adapter import BlenderHeadlessAdapter
from app.renderers.comfyui_adapter import ComfyUIVideoAdapter
from app.security import (
    get_license_risk_warning,
    resolve_safe_path,
    validate_commercial_license,
    validate_service_url,
)


def test_security_guardrails() -> None:
  """验证路径穿越、SSRF 防线及许可协议软提醒模式。"""
  with pytest.raises(HTTPException) as exc_info:
    resolve_safe_path("../../Windows/System32/drivers/etc/hosts")
  assert exc_info.value.status_code == 403

  with pytest.raises(ValueError):
    validate_service_url("http://169.254.169.254/latest/meta-data")

  assert validate_service_url("http://127.0.0.1:8188/") == "http://127.0.0.1:8188"

  # 默认软提醒模式：允许入库 CC-BY-NC-SA-4.0，但返回明确的风险提醒文案
  assert validate_commercial_license("CC-BY-NC-SA-4.0") == "CC-BY-NC-SA-4.0"
  assert "非商业" in get_license_risk_warning("CC-BY-NC-SA-4.0")
  assert validate_commercial_license("apache-2.0") == "APACHE-2.0"
  assert get_license_risk_warning("APACHE-2.0") == ""


def test_hybrid_router_and_workflows(tmp_path: Path) -> None:
  """验证分支 A (Blender) 与分支 B (ComfyUI 480P + 1080P 超分) 命令与工作流构建。"""
  assert isinstance(
      HybridRenderRouter.get_adapter("BLENDER_EEVEE"), BlenderHeadlessAdapter
  )
  assert isinstance(
      HybridRenderRouter.get_adapter("COMFYUI_WAN_I2V"), ComfyUIVideoAdapter
  )

  blender_adapter = BlenderHeadlessAdapter()
  cfg_path = tmp_path / "cfg.json"
  cfg_path.write_text("{}", encoding="utf-8")
  cmd = blender_adapter.build_command(cfg_path)
  assert "--disable-autoexec" in cmd
  assert "--background" in cmd

  comfy_adapter = ComfyUIVideoAdapter()
  ctx = ShotRenderContext(
      shot_id="s1",
      episode_id="e1",
      sequence_order=1,
      revision=2,
      render_engine="COMFYUI_WAN_I2V",
      is_golden_3s=True,
      dialogue_text="这一世，我要拿回属于我的一切！",
      action_prompt="dramatic close-up",
      camera_preset="DRAMATIC_ZOOM",
      max_duration_sec=2.5,
      bvh_motion_path="",
      keyframe_image_path="",
      merged_positive_prompt="linxi_face, 1girl, white dress, dramatic close-up",
      lora_path="loras/linxi_v1.safetensors",
      lora_weight=0.85,
      seed=123456,
  )
  gen_wf = comfy_adapter.build_generation_workflow(ctx, "linxi_ref.png")
  assert gen_wf["6"]["inputs"]["width"] == 480
  assert gen_wf["6"]["inputs"]["height"] == 832
  assert gen_wf["8"]["inputs"]["lora_name"] == "linxi_v1.safetensors"

  h3_ctx = ShotRenderContext(
      shot_id="s2",
      episode_id="e1",
      sequence_order=2,
      revision=1,
      render_engine="COMFYUI_MINIMAX_H3",
      is_golden_3s=True,
      dialogue_text="别碰他！",
      action_prompt="Ming dynasty rainy alley dramatic shot",
      camera_preset="DRAMATIC_ZOOM",
      max_duration_sec=2.4,
      bvh_motion_path="",
      keyframe_image_path="",
      merged_positive_prompt="Ming dynasty rainy alley dramatic shot",
      seed=7788,
  )
  h3_wf = comfy_adapter.build_generation_workflow(h3_ctx, "yuling_kf.png")
  assert h3_wf["1"]["inputs"]["unet_name"] == "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
  assert h3_wf["6"]["inputs"]["length"] % 17 == 5
  assert h3_wf["7"]["class_type"] == "BasicGuider"

  up_wf = comfy_adapter.build_upscale_workflow("raw_480p.mp4", "ep1_s1_1080p")
  assert up_wf["3"]["inputs"]["tile_size"] == 512
  assert up_wf["4"]["inputs"]["width"] == 1080
  assert up_wf["4"]["inputs"]["height"] == 1920
  assert up_wf["6"]["inputs"]["frame_rate"] == 30


def test_commercial_ffmpeg_composer_safe_zone_and_ducking(tmp_path: Path) -> None:
  """验证 22%~28% 安全区字幕、AI 水印及 Audio Ducking 混音命令构建。"""
  composer = CommercialFFmpegComposer()
  clip_file = tmp_path / "c1.mp4"
  clip_file.write_bytes(b"fake")
  ass_file = tmp_path / "sub.ass"

  composer.generate_safe_zone_ass(
      clips=[
          PreparedClip(
              shot_id="s1",
              video_path=clip_file,
              duration_sec=2.5,
              dialogue_text="三年之期已到！",
              tts_audio_path=None,
              sfx_audio_path=None,
          )
      ],
      output_ass_path=ass_file,
      enable_ai_watermark=True,
      watermark_text="内容由 AI 辅助生成",
      margin_v_ratio=0.25,
      font_name="Source Han Sans CN",
  )

  ass_content = ass_file.read_text(encoding="utf-8-sig")
  # 1920 * 0.25 = 480px，精准位于 22%~28% 底部安全区
  assert ",64,64,480,1" in ass_content
  assert "Source Han Sans CN" in ass_content
  assert "内容由 AI 辅助生成" in ass_content
  assert "三年之期已到！" in ass_content

  voice_file = tmp_path / "voice.wav"
  bgm_file = tmp_path / "bgm.mp3"
  voice_file.write_bytes(b"fake")
  bgm_file.write_bytes(b"fake")
  concat_file = tmp_path / "concat.txt"
  concat_file.write_text("file 'c1.mp4'\n", encoding="utf-8")

  master_cmd = composer.build_master_compose_command(
      concat_list_path=concat_file,
      ass_subtitle_path=ass_file,
      output_mp4_path=tmp_path / "master.mp4",
      voice_track_path=voice_file,
      bgm_path=bgm_file,
      enable_audio_ducking=True,
  )
  cmd_str = " ".join(master_cmd)
  assert "sidechaincompress" in cmd_str
  assert "yuv420p" in cmd_str
  assert "-ar 48000" in cmd_str
  assert "+faststart" in cmd_str


def test_actor_hub_and_reroll_api_flow(queue_without_renderer) -> None:
  """验证全局演员跨剧复用、Fish Speech 软提醒、Toonflow 画布导入导出与单镜头重抽。"""
  import uuid
  tag = uuid.uuid4().hex[:6]
  with TestClient(app) as client:
    # 1. 创建使用 Fish Speech + CC-BY-NC-SA-4.0 的演员：软提醒模式放行并返回 license_warning
    fish_resp = client.post(
        "/api/actors",
        json={
            "stage_name": f"软提醒测试演员_{tag}",
            "tts_provider": "fish_speech",
            "tts_voice_id": "fish_demo_01",
            "license_type": "CC-BY-NC-SA-4.0",
        },
    )
    assert fish_resp.status_code == 201
    assert "非商业" in fish_resp.json()["license_warning"]

    actor_resp = client.post(
        "/api/actors",
        json={
            "stage_name": f"林溪_Test_{tag}",
            "base_prompt": "1girl, black long hair",
            "tts_provider": "cosyvoice2",
            "tts_voice_id": "linxi_v1",
            "license_type": "COMMERCIAL_OWNED",
        },
    )
    assert actor_resp.status_code == 201
    assert actor_resp.json()["license_warning"] == ""
    actor_id = actor_resp.json()["id"]

    # 2. 创建项目与分集，绑定跨剧角色覆盖“苏婉”
    proj_resp = client.post(
        "/api/projects",
        json={"title": "豪门逆袭测试剧", "enable_ai_watermark": True},
    )
    assert proj_resp.status_code == 201
    proj_id = proj_resp.json()["id"]

    cast_resp = client.post(
        f"/api/projects/{proj_id}/casts",
        json={
            "actor_id": actor_id,
            "role_name": "苏婉",
            "outfit_override_prompt": "red evening gown",
            "is_lead": True,
        },
    )
    assert cast_resp.status_code == 201
    cast_id = cast_resp.json()["id"]

    ep_resp = client.post(
        f"/api/projects/{proj_id}/episodes",
        json={"episode_number": 1, "title": "第1集"},
    )
    assert ep_resp.status_code == 201
    ep_id = ep_resp.json()["id"]

    # 3. 从 Toonflow-app 无限画布 JSON 批量导入分镜（验证拓扑排序、自动匹配“苏婉”及混合路由）
    toonflow_canvas = {
        "toonflowCanvas": True,
        "viewport": {"x": 0, "y": 0, "zoom": 1},
        "nodes": [
            {
                "id": "n2",
                "type": "trumanMap",
                "position": {"x": 500, "y": 100},
                "label": "客厅对峙",
                "data": {
                    "promptModel": [[{"type": "Text", "text": "苏婉冷笑说道：“一切才刚开始。”"}]],
                    "duration": 2.6,
                },
            },
            {
                "id": "n1",
                "type": "videoGenerationNode",
                "position": {"x": 100, "y": 100},
                "label": "开局高燃特写",
                "data": {
                    "prompt": "苏婉猛然推开宴会大门，镜头急速推进",
                    "dialogue": "你不配站在我面前！",
                    "duration": 2.2,
                },
            },
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2"}],
    }
    import_resp = client.post(
        f"/api/toonflow/episodes/{ep_id}/import-canvas", json=toonflow_canvas
    )
    assert import_resp.status_code == 201
    imported_shots = import_resp.json()
    assert len(imported_shots) == 2
    # 拓扑排序确保 n1 在前（黄金前3秒 -> COMFYUI_WAN_I2V），n2 在后（trumanMap -> BLENDER_EEVEE）
    assert imported_shots[0]["render_engine"] == "COMFYUI_WAN_I2V"
    assert imported_shots[0]["is_golden_3s"] is True
    assert imported_shots[0]["cast_id"] == cast_id
    assert imported_shots[1]["render_engine"] == "BLENDER_EEVEE"
    assert imported_shots[1]["cast_id"] == cast_id
    assert imported_shots[1]["dialogue_text"] == "一切才刚开始。"

    # 4. 反向导出为 Toonflow 画布 JSON
    export_resp = client.get(f"/api/toonflow/episodes/{ep_id}/export-canvas")
    assert export_resp.status_code == 200
    exported = export_resp.json()
    assert exported["toonflowCanvas"] is True
    assert len(exported["nodes"]) == 2
    assert len(exported["edges"]) == 1

    # 5. 触发单镜头局部重抽，验证版本号递增且优先级置顶 (priority=10)
    reroll_resp = client.post(
        f"/api/projects/shots/{imported_shots[0]['id']}/reroll",
        json={"render_engine": "BLENDER_EEVEE", "seed": 998877},
    )
    assert reroll_resp.status_code == 200
    assert reroll_resp.json()["priority"] == 10

    # 6. 验证 Toonflow 原生 Provider 直连提交与任务查询接口
    prov_resp = client.post(
        "/api/toonflow/provider/generate-video",
        json={
            "model": "local-blender-eevee-1080p",
            "prompt": "林溪_Test 站在阳台上凝望夜景",
            "duration": 2.0,
        },
    )
    assert prov_resp.status_code == 200
    prov_task_id = prov_resp.json()["taskId"]
    poll_resp = client.get(f"/api/toonflow/provider/task/{prov_task_id}")
    assert poll_resp.status_code == 200
    assert poll_resp.json()["taskId"] == prov_task_id

    # 7. 验证 ComfyUI 错误提炼（融合 OpenMontage）
    from app.renderers.comfyui_client import compact_execution_error

    err_text = compact_execution_error([
        [
            "execution_error",
            {
                "node_type": "WanImageToVideo",
                "exception_type": "OutOfMemoryError",
                "exception_message": "CUDA out of memory\nstack trace...",
            },
        ]
    ])
    assert "[WanImageToVideo] OutOfMemoryError: CUDA out of memory" == err_text


def test_distributed_cluster_fallback_when_remote_offline(queue_without_renderer) -> None:
  """验证异地两台 5070 均离线/不可达时，安全校验放行 Tailscale 且自动回退本机 4060。"""
  import asyncio
  import uuid
  from app.queue.cluster_pool import cluster_pool

  # 1. 内网节点无需域名配置，远程域名需要显式授权。
  assert validate_service_url("http://100.64.0.11:8188/") == "http://100.64.0.11:8188"
  with pytest.raises(ValueError):
    validate_service_url("https://comfy-5070.example.com/")
  with pytest.raises(ValueError):
    validate_service_url("http://8.8.8.8:8188")

  tag = uuid.uuid4().hex[:6]
  with TestClient(app) as client:
    # 2. 注册两台当前不可达的异地 5070 节点（高优先级 10）
    n1 = client.post(
        "/api/nodes",
        json={
            "name": f"异地5070_A_{tag}",
            "base_url": "http://100.64.250.11:18188",
            "gpu_tier": "RTX_5070_8G",
            "priority": 10,
        },
    )
    assert n1.status_code == 201
    n2 = client.post(
        "/api/nodes",
        json={
            "name": f"异地5070_B_{tag}",
            "base_url": "http://100.64.250.12:18188",
            "gpu_tier": "RTX_5070_8G",
            "priority": 11,
        },
    )
    assert n2.status_code == 201

    # 3. 模拟 5070_A 离线但 5070_B 在线：必须优先命中 5070_B，绝不回退本机 4060！
    from unittest.mock import AsyncMock, patch
    from app.renderers.comfyui_client import ComfyUIClient

    async def _mock_health(self, timeout_sec: float = 3.0):
      if "100.64.250.12" in self.base_url:
        return {"online": True, "vram_free_mb": 7200.0, "gpu_name": "RTX 5070"}
      if "127.0.0.1" in self.base_url:
        return {"online": True, "vram_free_mb": 7000.0, "gpu_name": "RTX 4060"}
      return {"online": False, "error": "timeout"}

    with patch.object(ComfyUIClient, "check_health", new=_mock_health):
      cluster_pool._cooldown_until.clear()
      picked_remote = asyncio.run(cluster_pool.pick_available_comfy_node())
      assert picked_remote is not None
      assert picked_remote.is_local is False
      assert picked_remote.id == n2.json()["id"]

      # 4. 若 5070_A 与 5070_B 都被排除/不可用，才最后兜底回退到本机 4060
      picked_local = asyncio.run(
          cluster_pool.pick_available_comfy_node(
              exclude_node_ids={n1.json()["id"], n2.json()["id"]}
          )
      )
      assert picked_local is not None
      assert picked_local.is_local is True

    # 清理本次测试节点，避免污染真实节点列表
    client.delete(f"/api/nodes/{n1.json()['id']}")
    client.delete(f"/api/nodes/{n2.json()['id']}")


def test_antigravity_novel_director_parsing() -> None:
  """验证 Antigravity SDK 小说拆镜 JSON 解析、自动无字幕追加与角色绑定。"""
  from app.agents.novel_director import extract_json_array, normalize_director_shots
  from app.models import ActorAsset, ProjectActorCast

  raw_reply = """```json
  [
    {
      "role_name": "余令",
      "render_engine": "COMFYUI_MINIMAX_H3",
      "is_golden_3s": true,
      "dialogue_text": "别碰他，东西在我这里。",
      "action_prompt": "明末雨夜后巷，余令冷眼抬头",
      "camera_preset": "DRAMATIC_ZOOM",
      "max_duration_sec": 3.0
    }
  ]
  ```"""
  arr = extract_json_array(raw_reply)
  assert len(arr) == 1

  dummy_actor = ActorAsset(id="a1", stage_name="余令")
  dummy_cast = ProjectActorCast(id="c1", project_id="p1", actor_id="a1", role_name="余令")
  dummy_cast.actor = dummy_actor

  shots = normalize_director_shots(arr, [dummy_cast], start_sequence=1)
  assert shots[0]["cast_id"] == "c1"
  assert shots[0]["render_engine"] == "COMFYUI_MINIMAX_H3"
  assert "no subtitles" in shots[0]["action_prompt"].lower()


def test_universal_skill_loader_and_two_stage_keyframe() -> None:
  """验证通用多风格 SkillLoader、图片魔数防伪装与两段式关键帧优先路由。"""
  from fastapi import HTTPException
  from app.agents.skill_loader import assemble_stage_skills, resolve_style_profile
  from app.renderers.base import ShotRenderContext
  from app.renderers.comfyui_adapter import ComfyUIVideoAdapter
  from app.security import save_safe_image_bytes

  # 1. 多风格题材自动路由（二次元 / 现代爱情 / 写实古装 / 玄幻）
  assert resolve_style_profile("二次元动漫").style_key == "anime_2d"
  assert resolve_style_profile("都市甜宠爱情").style_key == "modern_romance"
  assert resolve_style_profile("古装权谋").style_key == "realistic_historical"
  assert resolve_style_profile("玄幻修仙").style_key == "fantasy_xianxia"

  anime_bundle = assemble_stage_skills("director_storyboard", "二次元漫剧")
  assert len(anime_bundle["loaded_files"]) >= 2
  assert "aiComicDrama" in " ".join(anime_bundle["loaded_files"])

  char_bundle = assemble_stage_skills("extract_characters", "都市爱情")
  assert len(char_bundle["loaded_files"]) >= 2

  # 2. 图片魔数安全校验：伪装脚本 .png 必须被拦截
  try:
    save_safe_image_bytes(
        original_filename="evil.png",
        content=b"<script>alert(1)</script>",
        subdir="test_tmp",
    )
    raise AssertionError("伪装脚本图片未被拦截！")
  except HTTPException as exc:
    assert exc.status_code == 400

  # 3. ComfyUI H3 3 级优先路由：锁定关键帧首图优先于尾帧接力
  adapter = ComfyUIVideoAdapter()
  adapter._uploaded_locked_keyframe = "locked_kf_001.png"
  adapter._uploaded_prev_last_frame = "prev_tail_001.png"
  ctx = ShotRenderContext(
      shot_id="s1",
      episode_id="ep1",
      sequence_order=2,
      revision=1,
      render_engine="COMFYUI_MINIMAX_H3",
      is_golden_3s=False,
      dialogue_text="别打了！我说！",
      action_prompt="近景特写",
      camera_preset="CLOSEUP_PAN",
      max_duration_sec=3.0,
      bvh_motion_path="",
      keyframe_image_path="assets/keyframes/locked_kf_001.png",
      actor_stage_name="测试演员",
      role_name="测试角色",
      merged_positive_prompt="测试提示词",
      negative_prompt="",
      actor_reference_image="",
      outfit_reference_image="",
      lora_path="",
      lora_trigger_word="",
      lora_weight=0.8,
      tts_provider="cosyvoice2",
      tts_voice_id="",
      model_3d_path="",
      model_3d_format="vrm",
      material_overrides={},
      chain_from_prev=True,
  )
  wf = adapter.build_generation_workflow(ctx, "ref_actor.png")
  assert wf["5"]["inputs"]["image"] == "locked_kf_001.png"
  assert "keyframe" in wf["16"]["inputs"]["filename_prefix"]


def test_continuity_ledger_rolling_and_api() -> None:
  """验证跨章连戏记忆账本滚动压缩、Prompt 格式化与 API 读写。"""
  from app.agents.continuity_ledger import (
      default_ledger,
      format_ledger_for_prompt,
      update_ledger_after_episode,
  )

  ledger = default_ledger()
  cast_info = {
      "c1": {"role_name": "女主林晚", "outfit": "雨夜黑色风衣，右臂擦伤"},
  }
  for ep_no in range(1, 7):
    ledger = update_ledger_after_episode(
        ledger,
        episode_number=ep_no,
        episode_title=f"第{ep_no}章",
        shots=[
            {
                "cast_id": "c1",
                "camera_preset": "MEDIUM_PUSH_IN",
                "action_prompt": f"第{ep_no}章结尾在雨夜天台对峙",
                "dialogue_text": f"第{ep_no}章核心台词",
            }
        ],
        cast_id_to_info=cast_info,
    )

  # 最近 5 集详情保留，第 1 集自动压缩到 rolling_summary
  assert len(ledger["episode_summaries"]) == 5
  assert ledger["episode_summaries"][0]["episode_number"] == 2
  assert "第1集" in ledger["rolling_summary"]
  assert ledger["character_states"]["女主林晚"]["last_episode"] == 6
  assert ledger["last_shot_anchor"]["episode_number"] == 6

  prompt_text = format_ledger_for_prompt(ledger)
  assert "跨章连戏记忆账本" in prompt_text
  assert "女主林晚" in prompt_text

  with TestClient(app) as client:
    proj = client.post(
        "/api/projects",
        json={"title": "连戏测试剧", "genre": "都市爱情"},
    ).json()
    put_resp = client.put(
        f"/api/projects/{proj['id']}/continuity-ledger",
        json=ledger,
    )
    assert put_resp.status_code == 200
    get_resp = client.get(f"/api/projects/{proj['id']}/continuity-ledger")
    assert get_resp.status_code == 200
    assert get_resp.json()["ledger"]["last_shot_anchor"]["episode_number"] == 6


def test_openai_gateway_image_config_and_crud() -> None:
  """验证 OpenAI 兼容 /v1/models 网关、双通道生图配置与项目/分集/分镜删除。"""
  with TestClient(app) as client:
    models_resp = client.get("/v1/models")
    assert models_resp.status_code == 200
    model_ids = [m["id"] for m in models_resp.json()["data"]]
    assert "antigravity-general" in model_ids
    assert "antigravity-director-historical" in model_ids

    cfg_put = client.put(
        "/api/projects/image-gen/config",
        json={
            "provider": "omniroute",
            "omniroute_base_url": "https://omni.example.com/v1",
            "omniroute_api_key": "sk-test-1234567890",
            "omniroute_image_model": "image-gen",
        },
    )
    assert cfg_put.status_code == 200
    assert cfg_put.json()["provider"] == "omniroute"
    assert "****" in cfg_put.json()["omniroute_api_key"]

    p_del = client.post("/api/projects", json={"title": "待删除废剧", "genre": "都市"}).json()
    ep_del = client.post(
        f"/api/projects/{p_del['id']}/episodes", json={"episode_number": 1, "title": "废集"}
    ).json()
    sh_del = client.post(
        f"/api/projects/episodes/{ep_del['id']}/shots", json={"sequence_order": 1, "action_prompt": "废镜"}
    ).json()
    assert client.delete(f"/api/projects/shots/{sh_del['id']}").status_code == 204
    assert client.delete(f"/api/projects/episodes/{ep_del['id']}").status_code == 204
    assert client.delete(f"/api/projects/{p_del['id']}").status_code == 204
