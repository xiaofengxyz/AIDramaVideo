"""幂等演示数据种子脚本。

在本地首次启动时初始化 2 位全局数字艺人、1 部示范短剧、跨剧换装选角与 2 个分镜，
并在 `backend/data/demo_toonflow_canvas.json` 生成可直接测试导入的 Toonflow 画布文件。
"""

import json
from pathlib import Path
import sys

# 将 backend 目录加入模块搜索路径
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
  sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal, init_db
from app.models import ActorAsset, Episode, Project, ProjectActorCast, Shot


def seed() -> None:
  """写入幂等演示数据（已存在则跳过）。"""
  settings.ensure_directories()
  init_db()

  with SessionLocal() as db:
    linxi = db.execute(
        select(ActorAsset).where(ActorAsset.stage_name == "林溪")
    ).scalar_one_or_none()
    if not linxi:
      linxi = ActorAsset(
          stage_name="林溪",
          gender="female",
          age_range="22-26",
          base_prompt="1girl, refined east asian heroine, dark long wavy hair, expressive eyes, anime cinematic lighting",
          negative_prompt="deformed hands, extra fingers, low quality, blurry, watermark",
          lora_trigger_word="linxi_heroine",
          lora_weight=0.82,
          tts_provider="cosyvoice2",
          tts_voice_id="cosy_linxi_queen_v1",
          model_3d_format="vrm",
          license_type="COMMERCIAL_OWNED",
          commercial_license_note="自有签约数字艺人，全链路商用合规",
      )
      db.add(linxi)

    luchen = db.execute(
        select(ActorAsset).where(ActorAsset.stage_name == "陆沉")
    ).scalar_one_or_none()
    if not luchen:
      luchen = ActorAsset(
          stage_name="陆沉",
          gender="male",
          age_range="26-30",
          base_prompt="1boy, sharp jawline, tailored black suit, ceo aura, dramatic rim light",
          negative_prompt="deformed hands, blurry, low quality",
          lora_trigger_word="luchen_ceo",
          lora_weight=0.8,
          tts_provider="fish_speech",
          tts_voice_id="fish_luchen_deep_v1",
          model_3d_format="fbx",
          license_type="CC-BY-NC-SA-4.0",
          commercial_license_note="测试 Fish Speech 音色软提醒模式（正式商用可切换 CosyVoice2）",
      )
      db.add(luchen)
    db.flush()

    proj = db.execute(
        select(Project).where(Project.title == "豪门逆袭：三年之期")
    ).scalar_one_or_none()
    if not proj:
      proj = Project(
          title="豪门逆袭：三年之期",
          genre="都市逆袭",
          enable_ai_watermark=True,
          watermark_text="内容由 AI 辅助生成",
      )
      db.add(proj)
      db.flush()

      cast_suwan = ProjectActorCast(
          project_id=proj.id,
          actor_id=linxi.id,
          role_name="苏婉",
          role_description="隐忍三年后强势归来的真千金",
          outfit_override_prompt="wearing crimson velvet evening gown, pearl earrings, updo hair",
          is_lead=True,
      )
      db.add(cast_suwan)
      db.flush()

      ep1 = Episode(
          project_id=proj.id,
          episode_number=1,
          title="第 1 集：宴会厅打脸开局",
      )
      db.add(ep1)
      db.flush()

      db.add_all([
          Shot(
              episode_id=ep1.id,
              sequence_order=1,
              cast_id=cast_suwan.id,
              render_engine="BLENDER_EEVEE",
              is_golden_3s=False,
              dialogue_text="三年前你们把我赶出苏家，今天该连本带利还回来了。",
              action_prompt="苏婉推开宴会大门，镜头中景推进，全场震惊",
              camera_preset="MEDIUM_PUSH_IN",
              max_duration_sec=2.4,
          ),
          Shot(
              episode_id=ep1.id,
              sequence_order=2,
              cast_id=cast_suwan.id,
              render_engine="COMFYUI_WAN_I2V",
              is_golden_3s=True,
              dialogue_text="这份股权转让书，看清楚签字的是谁！",
              action_prompt="close-up dramatic stare, wind blowing hair, cinematic flash",
              camera_preset="DRAMATIC_ZOOM",
              max_duration_sec=2.6,
          ),
      ])

    db.commit()

  # 生成一份可直接用于界面【导入 Toonflow 画布 JSON】测试的样例画布
  sample_canvas = {
      "toonflowCanvas": True,
      "viewport": {"x": 0, "y": 0, "zoom": 1},
      "nodes": [
          {
              "id": "tf_shot_1",
              "type": "videoGenerationNode",
              "position": {"x": 100, "y": 120},
              "label": "高燃摔杯特写",
              "data": {
                  "prompt": "苏婉将香槟杯重重放下，眼神冰冷凌厉，特写慢动作",
                  "dialogue": "从今天起，苏氏集团我说了算！",
                  "duration": 2.2,
              },
          },
          {
              "id": "tf_shot_2",
              "type": "trumanMap",
              "position": {"x": 540, "y": 120},
              "label": "宴会厅全景对峙",
              "data": {
                  "promptModel": [
                      [
                          {
                              "type": "Text",
                              "text": "苏婉转身面向全场宾客，说道：“还有谁有意见？”",
                          }
                      ]
                  ],
                  "duration": 2.5,
              },
          },
      ],
      "edges": [{"id": "tf_edge_1", "source": "tf_shot_1", "target": "tf_shot_2"}],
  }
  canvas_file = settings.data_dir / "demo_toonflow_canvas.json"
  canvas_file.write_text(
      json.dumps(sample_canvas, ensure_ascii=False, indent=2), encoding="utf-8"
  )
  print(f"演示数据初始化完成！Toonflow 样例画布已生成: {canvas_file}")


if __name__ == "__main__":
  seed()
