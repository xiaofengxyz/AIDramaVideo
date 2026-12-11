"""《哈哈哈，大明》EP001 端到端全链路商业短剧生成脚本。

完整跑通：
1. 读取 D:\workplace\drama\drama-platform 真实 3D 角色 (.glb) 与 EP001 剧本；
2. 注册全局跨剧演员资产（余令 / 谭顺 / 孙公公）并绑定剧组选角；
3. 按 Toonflow-app 标准 toonflowCanvas JSON 拆解并导入 4 镜高爽感分镜；
4. 单卡串行调用 Blender 4.5 Eevee Next 无头渲染 1080x1920 30fps 镜头；
5. 自动执行 Visual QA 视觉废片质检；
6. 调用 CommercialFFmpegComposer 合成红果标准商业母带（25% 安全区思源黑体字幕 + AI 水印 + H.264/AAC 48kHz）。
"""

import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import sys

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
  sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.config import settings
from app.database import SessionLocal, init_db
from app.integrations.toonflow_bridge import parse_toonflow_canvas_to_shots
from app.models import ActorAsset, Episode, Project, ProjectActorCast, Shot
from app.postprod.ffmpeg_composer import CommercialFFmpegComposer
from app.qa.visual_qa import visual_qa_checker
from app.renderers.base import ShotRenderContext
from app.renderers.blender_adapter import BlenderHeadlessAdapter

DRAMA_ROOT = Path(r"D:\workplace\drama\drama-platform")


def _copy_actor_glb(src: Path, target_name: str) -> str:
  """将外部 3D 模型安全拷贝至沙箱 assets/actors 目录并返回相对路径。"""
  dest_dir = settings.asset_dir / "actors" / "hahaha_daming"
  dest_dir.mkdir(parents=True, exist_ok=True)
  dest = dest_dir / target_name
  if not dest.exists():
    shutil.copy2(src, dest)
  return dest.relative_to(settings.data_dir).as_posix()


async def main() -> None:
  settings.ensure_directories()
  init_db()

  # 1. 拷贝《哈哈哈，大明》真实 3D 绑定人物模型进入资产沙箱
  yuling_glb = _copy_actor_glb(
      DRAMA_ROOT / r"actors\yuling\v023\publish\yuling_runtime.glb",
      "yuling_runtime.glb",
  )
  tanshun_glb = _copy_actor_glb(
      DRAMA_ROOT / r"actors\tanshun\v008\publish\tanshun_runtime.glb",
      "tanshun_runtime.glb",
  )
  sungonggong_glb = _copy_actor_glb(
      DRAMA_ROOT / r"actors\sungonggong\v005\publish\sungonggong_runtime.glb",
      "sungonggong_runtime.glb",
  )

  # 2. 写入全局跨剧演员库 + 项目 + 选角换装映射
  with SessionLocal() as db:
    actor_specs = [
        ("余令", "male", "16-18", "Ming dynasty young boy, resilient eyes, linen robe", yuling_glb),
        ("谭顺", "male", "28-35", "Ming dynasty imperial guard, stern expression, dark uniform", tanshun_glb),
        ("孙公公", "male", "45-55", "Ming dynasty court eunuch godfather, mysterious aura, embroidered robe", sungonggong_glb),
    ]
    actors_by_name = {}
    for stage_name, gender, age_range, prompt, glb_rel in actor_specs:
      actor = db.execute(
          select(ActorAsset).where(ActorAsset.stage_name == stage_name)
      ).scalar_one_or_none()
      if not actor:
        actor = ActorAsset(
            stage_name=stage_name,
            gender=gender,
            age_range=age_range,
            base_prompt=prompt,
            tts_provider="cosyvoice2",
            tts_voice_id=f"cosy_{stage_name}_v1",
            model_3d_path=glb_rel,
            model_3d_format="glb",
            license_type="COMMERCIAL_OWNED",
            commercial_license_note="来源：D:\\workplace\\drama\\drama-platform 自有 3D 资产",
        )
        db.add(actor)
        db.flush()
      else:
        actor.model_3d_path = glb_rel
        actor.model_3d_format = "glb"
      actors_by_name[stage_name] = actor

    proj = db.execute(
        select(Project).where(Project.title == "哈哈哈，大明")
    ).scalar_one_or_none()
    if not proj:
      proj = Project(
          title="哈哈哈，大明",
          genre="古装权谋",
          enable_ai_watermark=True,
          watermark_text="内容由 AI 辅助生成",
      )
      db.add(proj)
      db.flush()

    cast_defs = [
        ("余令", "余令", "破旧麻布短褐，雨夜微湿", True),
        ("谭顺", "锦衣卫校尉", "暗色飞鱼服，腰佩绣春刀", False),
        ("孙公公", "干爹", "明末大太监绣纹大氅，手持油纸伞", False),
    ]
    for stage_name, role_name, outfit, is_lead in cast_defs:
      cast = db.execute(
          select(ProjectActorCast).where(
              ProjectActorCast.project_id == proj.id,
              ProjectActorCast.role_name == role_name,
          )
      ).scalar_one_or_none()
      if not cast:
        cast = ProjectActorCast(
            project_id=proj.id,
            actor_id=actors_by_name[stage_name].id,
            role_name=role_name,
            outfit_override_prompt=outfit,
            is_lead=is_lead,
        )
        db.add(cast)
        db.flush()

    ep = db.execute(
        select(Episode).where(
            Episode.project_id == proj.id, Episode.episode_number == 1
        )
    ).scalar_one_or_none()
    if not ep:
      ep = Episode(
          project_id=proj.id,
          episode_number=1,
          title="EP001：雨夜后巷，腰牌与干爹",
      )
      db.add(ep)
      db.flush()

    # 3. 构造标准 Toonflow 无限画布 JSON 并通过桥接器解析入库
    hahaha_canvas = {
        "toonflowCanvas": True,
        "viewport": {"x": 0, "y": 0, "zoom": 1},
        "nodes": [
            {
                "id": "sc010",
                "type": "trumanMap",
                "position": {"x": 100, "y": 100},
                "label": "SC010 昏暗后巷的盘问",
                "data": {
                    "prompt": "余令挡在同伴身前，明末雨夜后巷，中景推进",
                    "dialogue": "余令：别碰他。东西在我这里。",
                    "duration": 2.4,
                },
            },
            {
                "id": "sc020",
                "type": "trumanMap",
                "position": {"x": 520, "y": 100},
                "label": "SC020 假的坦白",
                "data": {
                    "prompt": "锦衣卫校尉扯出红线与木珠，近景压迫",
                    "dialogue": "校尉：你把我当傻子？",
                    "duration": 2.2,
                },
            },
            {
                "id": "sc025",
                "type": "trumanMap",
                "position": {"x": 940, "y": 100},
                "label": "SC025 余令反击",
                "data": {
                    "prompt": "余令克制抬眼直视校尉，眼神凌厉",
                    "dialogue": "余令：想活命，就别替别人认罪。",
                    "duration": 2.4,
                },
            },
            {
                "id": "sc030",
                "type": "trumanMap",
                "position": {"x": 1360, "y": 100},
                "label": "SC030 干爹现身",
                "data": {
                    "prompt": "干爹撑伞现身巷口，亮出真正腰牌，低机位推近",
                    "dialogue": "干爹：从今天起，你可以叫我干爹。",
                    "duration": 2.6,
                },
            },
        ],
        "edges": [
            {"id": "e1", "source": "sc010", "target": "sc020"},
            {"id": "e2", "source": "sc020", "target": "sc025"},
            {"id": "e3", "source": "sc025", "target": "sc030"},
        ],
    }

    canvas_out = settings.data_dir / "hahaha_daming_ep001_toonflow_canvas.json"
    canvas_out.write_text(
        json.dumps(hahaha_canvas, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 清空该集旧演示分镜，确保幂等重跑
    old_shots = db.execute(select(Shot).where(Shot.episode_id == ep.id)).scalars().all()
    for s in old_shots:
      db.delete(s)
    db.flush()

    casts = list(
        db.execute(
            select(ProjectActorCast)
            .options(joinedload(ProjectActorCast.actor))
            .where(ProjectActorCast.project_id == proj.id)
        )
        .scalars()
        .all()
    )
    parsed_shots = parse_toonflow_canvas_to_shots(hahaha_canvas, casts, start_sequence=1)

    camera_presets = ["MEDIUM_PUSH_IN", "CLOSEUP_PAN", "DRAMATIC_ZOOM", "PULL_OUT_REVEAL"]
    created_shot_ids = []
    for idx, item in enumerate(parsed_shots):
      # 本次实测全量使用已就绪的分支 A (Blender 4.5 Eevee Next 1080x1920 直出)
      item["render_engine"] = "BLENDER_EEVEE"
      item["camera_preset"] = camera_presets[idx % len(camera_presets)]
      shot = Shot(episode_id=ep.id, **item)
      db.add(shot)
      db.flush()
      created_shot_ids.append(shot.id)
    db.commit()
    episode_id = ep.id
    project_id = proj.id

  # 4. 严格单卡串行渲染 4 个真实 3D 镜头 + Visual QA 质检
  adapter = BlenderHeadlessAdapter()
  for shot_id in created_shot_ids:
    with SessionLocal() as db:
      shot = db.execute(
          select(Shot)
          .options(
              joinedload(Shot.cast).joinedload(ProjectActorCast.actor),
              joinedload(Shot.episode).joinedload(Episode.project),
          )
          .where(Shot.id == shot_id)
      ).scalar_one()
      ctx = ShotRenderContext.from_orm_shot(shot)

    print(
        f">>> 正在渲染镜头 #{ctx.sequence_order} | 角色: {ctx.role_name} "
        f"| 模型: {Path(ctx.model_3d_path).name} | 运镜: {ctx.camera_preset}"
    )
    res = await adapter.render(ctx)
    qa = await visual_qa_checker.inspect_video(settings.data_dir / res.final_1080p_path)
    print(
        f"    渲染完成 -> {res.final_1080p_path} | Visual QA: score={qa.score}, "
        f"passed={qa.passed}, {qa.width}x{qa.height}@{qa.fps}fps, issues={qa.issues}"
    )

    with SessionLocal() as db:
      shot = db.get(Shot, shot_id)
      shot.raw_video_path = res.raw_video_path
      shot.upscaled_video_path = res.final_1080p_path
      shot.status = "READY" if qa.passed else "QA_FAILED"
      db.commit()

  # 5. 商业后期 FFmpeg 母带合成
  with SessionLocal() as db:
    episode = db.execute(
        select(Episode)
        .options(joinedload(Episode.project), joinedload(Episode.shots))
        .where(Episode.id == episode_id)
    ).unique().scalar_one()
    ordered_shots = sorted(episode.shots, key=lambda s: s.sequence_order)

    composer = CommercialFFmpegComposer()
    master_rel = await composer.compose_episode(
        episode=episode,
        project=episode.project,
        shots=ordered_shots,
        options={
            "enable_ai_watermark": True,
            "trim_silence_frames": True,
            "enable_audio_ducking": True,
        },
    )
    episode.final_video_path = master_rel
    episode.status = "READY"
    db.commit()

  master_abs = (settings.data_dir / master_rel).resolve()
  print("\n============================================================")
  print(f"成片合成成功: {master_abs}")
  probe = subprocess.check_output(
      [
          settings.ffprobe_executable,
          "-v",
          "error",
          "-show_entries",
          "format=duration,size:stream=codec_type,codec_name,width,height,pix_fmt,r_frame_rate,sample_rate",
          "-of",
          "default=noprint_wrappers=1",
          str(master_abs),
      ],
      text=True,
  )
  print("--- ffprobe 商业母带验片结果 ---")
  print(probe.strip())
  print("============================================================")


if __name__ == "__main__":
  asyncio.run(main())
