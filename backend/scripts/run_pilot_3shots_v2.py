"""V2 精修 3 镜连续样片端到端实测脚本（验证全部 5 项导演与架构升级）。

验收重点：
1. 真人 35mm 古装电影写实定妆照（余令 / 11岁人类少年小老虎 / 狗爷），告别 3D 假人感；
2. 镜 #2 开启 `chain_from_prev=True`（自动抽取镜 #1 尾帧作为首帧），实现零跳切无缝衔接；
3. 三段式防串词 Prompt + 一镜一说话人 ≤15 字标准普通话，严禁角色名/旁白入词；
4. 彻底清洗“小老虎”动物歧义；
5. FFmpeg 保留 H3 原生中文口型音轨 + 单层思源黑体 25% 安全区字幕 + AI 合规水印。
"""

import asyncio
from pathlib import Path
import subprocess
import sys

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
  sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.config import settings
from app.database import SessionLocal, init_db
from app.models import ActorAsset, Episode, Project, ProjectActorCast, Shot
from app.postprod.ffmpeg_composer import CommercialFFmpegComposer
from app.renderers.base import ShotRenderContext
from app.renderers.comfyui_adapter import ComfyUIVideoAdapter
from app.renderers.comfyui_client import ComfyUIClient

ARTIFACT_DIR = Path(
    r"C:\Users\bibao\.gemini\antigravity\brain\4d5cd418-f3a0-4a3b-91b7-d79d4c7e6354"
)


def _convert_live_portrait(src_jpg: Path, dest_png_name: str) -> str:
  dest_dir = settings.asset_dir / "actors" / "hahaha_daming_live"
  dest_dir.mkdir(parents=True, exist_ok=True)
  dest = dest_dir / dest_png_name
  cmd = [
      settings.ffmpeg_executable,
      "-y",
      "-i",
      str(src_jpg.resolve()),
      "-vf",
      "scale=480:864:force_original_aspect_ratio=increase,crop=480:864",
      str(dest.resolve()),
  ]
  subprocess.run(cmd, shell=False, check=True, capture_output=True)
  return dest.relative_to(settings.data_dir).as_posix()


async def main() -> None:
  settings.ensure_directories()
  init_db()

  # 1. 转换并落盘 3 张真人 35mm 古装电影定妆照
  yuling_rel = _convert_live_portrait(
      ARTIFACT_DIR / "yuling_live_1796892383507.jpg", "yuling_live.png"
  )
  xiaolaohu_rel = _convert_live_portrait(
      ARTIFACT_DIR / "xiaolaohu_live_1796892434410.jpg", "xiaolaohu_live.png"
  )
  gouye_rel = _convert_live_portrait(
      ARTIFACT_DIR / "gouye_live_1796892468050.jpg", "gouye_live.png"
  )

  with SessionLocal() as db:
    actor_updates = [
        ("余令", "male", "6", "明末六岁瘦小清秀人类男童，灰蓝补丁交领旧麻布衣，眼神异常冷静", yuling_rel),
        ("小老虎", "male", "11", "明末十一岁瘦弱人类男童，破旧粗布褐色短褐，嘴角微带淤青", xiaolaohu_rel),
        ("狗爷", "male", "38", "明末京城城南恶汉头目，满脸络腮胡与黑泥污渍，破旧深灰短打，凶狠暴躁", gouye_rel),
    ]
    actors = {}
    for stage_name, gender, age_range, base_prompt, rel_png in actor_updates:
      actor = db.execute(
          select(ActorAsset).where(ActorAsset.stage_name == stage_name)
      ).scalar_one_or_none()
      if not actor:
        actor = ActorAsset(
            stage_name=stage_name,
            gender=gender,
            age_range=age_range,
            base_prompt=base_prompt,
            portrait_path=rel_png,
            turnaround_front_path=rel_png,
            tts_provider="cosyvoice2",
            license_type="COMMERCIAL_OWNED",
            commercial_license_note="35mm 真人古装电影写实定妆照",
        )
        db.add(actor)
        db.flush()
      else:
        actor.portrait_path = rel_png
        actor.turnaround_front_path = rel_png
        actor.base_prompt = base_prompt
      actors[stage_name] = actor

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

    cast_map = {}
    for role_name, is_lead in [("余令", True), ("小老虎", False), ("狗爷", False)]:
      cast = db.execute(
          select(ProjectActorCast).where(
              ProjectActorCast.project_id == proj.id,
              ProjectActorCast.role_name == role_name,
          )
      ).scalar_one_or_none()
      if not cast:
        cast = ProjectActorCast(
            project_id=proj.id,
            actor_id=actors[role_name].id,
            role_name=role_name,
            is_lead=is_lead,
        )
        db.add(cast)
        db.flush()
      cast_map[role_name] = cast

    ep = db.execute(
        select(Episode).where(
            Episode.project_id == proj.id, Episode.episode_number == 3
        )
    ).scalar_one_or_none()
    if not ep:
      ep = Episode(
          project_id=proj.id,
          episode_number=3,
          title="V2 精修 3 镜连续样片（写实真人+首尾帧衔接+标准普通话）",
      )
      db.add(ep)
      db.flush()
    else:
      for old_s in db.execute(select(Shot).where(Shot.episode_id == ep.id)).scalars().all():
        db.delete(old_s)
      db.flush()

    # 3 镜精修脚本：严格一镜一说话人、≤15字纯普通话对白、第2镜开启首尾帧衔接
    pilot_shots = [
        (
            "狗爷",
            False,
            "偷锦衣卫腰牌，藏哪儿去了？",
            "明末京城城南阴冷青砖破院，暖黄灯笼与冷灰天光。侧45度中景微俯拍，满脸络腮胡黑泥的恶汉<Picture 1>凶狠弯腰一把揪住地上六岁男童<Picture 2>的衣领，怒目圆睁咬牙切齿质问，环境中有雨滴与急促呼吸声。",
            "DRAMATIC_ZOOM",
            [yuling_rel],
        ),
        (
            "余令",
            True,  # 首尾帧链式衔接：自动用镜 #1 尾帧作为本镜首帧！
            "别打了！我说，我说！",
            "紧接首帧同一破院与光影，六岁灰蓝补丁衣男童挣脱衣领猛地向前扑倒护住身旁同伴，仰起清秀而倔强的脸庞，眼眶微红急切嘶喊，动作连贯自然无跳切。",
            "MEDIUM_PUSH_IN",
            [],
        ),
        (
            "小老虎",
            False,
            "别管我，你快跑！",
            "明末同一青砖破院墙根，侧45度近景，十一岁瘦弱人类男童<Picture 1>（身穿粗布褐衣、嘴角带淤青，绝非动物）倒在湿冷青石地上，艰难抬眼看向挡在身前的六岁男童<Picture 2>，神情悲壮虚弱地轻声催促。",
            "CLOSEUP_PAN",
            [yuling_rel],
        ),
    ]

    shot_records = []
    for idx, (role_name, chain_prev, dialogue, action_prompt, cam, extra_refs) in enumerate(pilot_shots, start=1):
      shot = Shot(
          episode_id=ep.id,
          sequence_order=idx,
          cast_id=cast_map[role_name].id,
          render_engine="COMFYUI_MINIMAX_H3",
          is_golden_3s=(idx == 1),
          chain_from_prev=chain_prev,
          dialogue_text=dialogue,
          action_prompt=action_prompt,
          camera_preset=cam,
          max_duration_sec=5.0,
          status="RENDERING",
      )
      db.add(shot)
      db.flush()
      shot_records.append((shot.id, extra_refs))
    db.commit()
    episode_id = ep.id

  # 2. 严格按序渲染 3 镜（镜 #2 自动抽取镜 #1 最后一帧做首帧衔接）
  adapter = ComfyUIVideoAdapter(client=ComfyUIClient())
  prev_video_rel = ""

  for shot_id, extra_refs in shot_records:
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
      ctx.extra_reference_images = list(extra_refs)

    if ctx.chain_from_prev and prev_video_rel:
      prev_mp4 = (settings.data_dir / prev_video_rel).resolve()
      lf_path = settings.temp_dir / f"v2_pilot_last_frame_s{ctx.sequence_order - 1}.png"
      subprocess.run(
          [
              settings.ffmpeg_executable,
              "-y",
              "-sseof",
              "-0.08",
              "-i",
              str(prev_mp4),
              "-vframes",
              "1",
              "-vf",
              "scale=480:864:force_original_aspect_ratio=increase,crop=480:864",
              str(lf_path.resolve()),
          ],
          shell=False,
          check=True,
          capture_output=True,
      )
      ctx.prev_shot_last_frame_path = lf_path.relative_to(settings.data_dir).as_posix()
      print(f">>> 镜 #{ctx.sequence_order} 已开启首尾帧衔接，抽取上一镜尾帧: {lf_path.name}")

    print(
        f">>> 正在渲染 V2 镜 #{ctx.sequence_order} | 主说话人: {ctx.role_name} "
        f"| chain_from_prev={ctx.chain_from_prev} | 台词: {ctx.dialogue_text}"
    )
    res = await adapter.render(ctx)
    prev_video_rel = res.final_1080p_path
    print(f"    完成 -> {res.final_1080p_path}")

    with SessionLocal() as db:
      shot = db.get(Shot, shot_id)
      shot.raw_video_path = res.raw_video_path
      shot.upscaled_video_path = res.final_1080p_path
      shot.status = "READY"
      db.commit()

  # 3. 合成最终 15 秒红果 1080x1920 商业样片母带（保留 H3 原生普通话口型音轨 + 思源黑体安全区字幕）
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
            "trim_silence_frames": False,
            "enable_audio_ducking": True,
        },
    )
    episode.final_video_path = master_rel
    episode.status = "READY"
    db.commit()

  master_abs = (settings.data_dir / master_rel).resolve()
  print(f"\nV2_PILOT_3SHOTS_OK: {master_abs}")


if __name__ == "__main__":
  asyncio.run(main())
