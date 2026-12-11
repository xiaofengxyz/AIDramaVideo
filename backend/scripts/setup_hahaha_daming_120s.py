"""《哈哈哈，大明》第 1 章《干爹》120 秒完整正片（24 段 × 5 秒）入库与自动排队脚本。

严格遵循原著 chapter-001.txt 完整剧情脉络，全部 24 镜采用 MiniMax H3 R2V
多角色参考图音画同步管线，确保：
1. 人物一致性：余令 / 小老虎 / 谭顺全程绑定已审核高清正面定妆照；
2. 说话与口型一致性：每镜明确标明说话人、表情动作与中文对白，H3 原生生成中文配音与同步口型；
3. 无重复字幕：每镜强制要求纯净电影画面无内置字幕，最终由 FFmpeg 统一烧录 25% 安全区思源黑体字幕；
4. 后台页面可视化操控：入库后打开 http://localhost:5173 即可实时查看进度、单镜预览、防废片重抽与一键合成。
"""

import json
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
from app.integrations.toonflow_bridge import export_episode_to_toonflow_canvas
from app.models import ActorAsset, Episode, Project, ProjectActorCast, RenderTask, Shot
from app.queue.gpu_queue import gpu_queue

DRAMA_ROOT = Path(r"D:\workplace\drama\drama-platform")

# 统一直观的视觉基调（保证 24 镜明末京城城南破院氛围高度连贯）
SCENE_STYLE = (
    "明末万历三十五年京城城南阴冷破败后院，青砖灰瓦，暖黄灯笼与冷灰蓝天光交织，电影级古装短剧写实质感。"
    "纯净电影画面，无任何字幕、无文字、无水印（no subtitles, no captions, no text on screen）。"
)

# 24 段 × 5 秒 = 120 秒完整第 1 章《干爹》分镜脚本
# 格式: (主角色名, 镜头描述含说话人与口型指令, 字幕台词, 运镜)
CHAPTER_1_SHOTS = [
    (
        "余令",
        "中景特写，瘦小干净的五岁男童<Picture 1>余令蜷缩在湿冷青砖墙根抱头挨打，衣衫破旧却整理平整。画外恶汉怒骂声与拳脚闷响，余令咬牙忍痛，眼神异常冷静。",
        "狗日的，偷什么不好，敢偷锦衣卫的腰牌！",
        "DRAMATIC_ZOOM",
    ),
    (
        "小老虎",
        "近景切到一旁的十一岁瘦弱少年<Picture 1>小老虎，他嘴角渗血倒在地上眼神绝望认命，呼吸微弱，不再挣扎。背景阴暗破院，压抑悲凉的古装配乐。",
        "小老虎嘴角淌血，仿佛认命般不再动弹。",
        "CLOSEUP_PAN",
    ),
    (
        "余令",
        "激烈动作镜头，余令<Picture 1>猛地扑过去用瘦小身躯死死护住地上的小老虎<Picture 2>，仰头撕心裂肺大喊，口型清晰同步中文台词：“别打了，别打了！我说，我说！”",
        "别打了，别打了！我说，我说！",
        "DRAMATIC_ZOOM",
    ),
    (
        "余令",
        "中景，一只粗壮肮脏的大手将余令<Picture 1>从地上提溜起来，余令悬空喘着粗气，强忍疼痛冷静地瞪着前方，衣领虽破但脸庞清秀干净。",
        "小杂种，最好说实话！",
        "MEDIUM_PUSH_IN",
    ),
    (
        "余令",
        "余令<Picture 1>近景慢推，他一边揉着发疼的脖子，一边眼神扫过破院角落，神情冷静沉稳得完全不像六七岁孩童，耳边是微风与远处京城市井喧嚣。",
        "来北京三年，这还是第一次惹上锦衣卫。",
        "CLOSEUP_PAN",
    ),
    (
        "谭顺",
        "中远景切向破院正中，身穿暗色锦衣卫官服、腰佩绣春刀的百户<Picture 1>谭顺端坐破太师椅上，气度沉稳淡然，目光如鹰审视着被拖过来的余令<Picture 2>。",
        "爷，有信了！东西呢？",
        "PULL_OUT_REVEAL",
    ),
    (
        "余令",
        "中景，余令<Picture 1>被狠狠踹翻在谭顺<Picture 2>面前青石地上，他捂着肚子咬紧牙关抬头，口型清晰坚定说出中文台词：“在西头破庙的水沟里面！”",
        "在西头破庙的水沟里面！",
        "DRAMATIC_ZOOM",
    ),
    (
        "谭顺",
        "近景特写，锦衣卫百户<Picture 1>谭顺眉头微松，眼神威严冷峻，嘴唇微动沉声下令，口型精准同步中文台词：“寻来！”周围隐约可见持刀锦衣卫领命快步离去。",
        "寻来！",
        "MEDIUM_PUSH_IN",
    ),
    (
        "谭顺",
        "中景双人，谭顺<Picture 1>身旁坐着一位无须、气度儒雅富贵、手搓玉扳指的东厂太监孙公公，孙公公微笑开口调侃，声音沉稳不阴柔：“谭百户，下次再丢了，保不齐掉脑袋。”",
        "谭百户，下次若是再丢了，保不齐掉脑袋。",
        "CLOSEUP_PAN",
    ),
    (
        "谭顺",
        "近景，谭顺<Picture 1>不咸不淡地冷笑一声，嘴唇开合口型同步淡淡回应：“定然，回去定好好教训！”神色间透着锦衣卫与东厂暗流涌动的锋芒。",
        "定然，回去定好好教训！",
        "MEDIUM_PUSH_IN",
    ),
    (
        "余令",
        "中景，孙公公起身走到余令<Picture 1>身前蹲下，饶有兴致地上下打量他，赞赏笑道：“被打成这样还敢扑过去救人，有胆识，这小子咱家要了！”余令警惕盯着他。",
        "有胆识，这小子咱家要了！",
        "MEDIUM_PUSH_IN",
    ),
    (
        "余令",
        "近景对打，孙公公和颜悦色询问：“小子，可愿跟干爹我享福去？”余令<Picture 1>毫不犹豫皱眉直视对方，口型干脆利落吐出两个字：“不要！”",
        "小子，可愿跟干爹享福去？——不要！",
        "DRAMATIC_ZOOM",
    ),
    (
        "谭顺",
        "中景，原本满怀杀意的谭顺<Picture 1>听闻余令<Picture 2>干脆拒绝，竟意外笑了起来，重新打量眼前干净秀气的小乞儿，眼神闪过一丝欣赏。",
        "干净秀气，倒不像个普通乞丐。",
        "CLOSEUP_PAN",
    ),
    (
        "谭顺",
        "冷峻中景，孙公公转身冷声发问：“谭百户，偷锦衣卫腰牌依律当如何处置？”谭顺<Picture 1>目光一凝，口型清晰冷声宣判：“偷锦衣卫腰牌，依律当斩！”",
        "偷锦衣卫腰牌，依律当斩！",
        "DRAMATIC_ZOOM",
    ),
    (
        "余令",
        "低机位仰拍特写，余令<Picture 1>缓缓站起身，抹去嘴角灰尘，迎着寒风无所畏惧地直视前方，嘴角扯出一丝倔强冷笑，口型清晰豪横喊道：“人死鸟朝天，刀快些，我活够了！”",
        "人死鸟朝天，刀快些，我活够了！",
        "DRAMATIC_ZOOM",
    ),
    (
        "谭顺",
        "凌厉动作特写，谭顺<Picture 1>大喝一声“好小子，那我就斩了你！”唰的一声抽出绣春刀，寒光一闪，锋利刀刃精准停在余令<Picture 2>纤细的脖颈一寸前，金属嗡鸣刺耳。",
        "好小子，那我就斩了你！",
        "DRAMATIC_ZOOM",
    ),
    (
        "谭顺",
        "极近景，余令<Picture 2>闭眼片刻后猛然睁眼毫不退缩，谭顺<Picture 1>收刀入鞘，忍不住大笑赞叹，口型清晰：“呦，倒真是个不怕死的有种小子！”",
        "呦，倒真是个不怕死的有种小子！",
        "CLOSEUP_PAN",
    ),
    (
        "谭顺",
        "中景，东厂孙公公脸色一沉，甩袖起身冷哼一声：“谭百户，等着吃挂落吧！”谭顺<Picture 1>抱拳淡淡回敬，口型清晰：“不劳孙公公费心！”两人剑拔弩张。",
        "谭百户，等着吃挂落吧！——不劳费心！",
        "PULL_OUT_REVEAL",
    ),
    (
        "小老虎",
        "情绪转折中景，一旁受伤的十一岁少年<Picture 1>小老虎眼看贵人要走，眼神闪过决绝，猛地强忍剧痛跪爬向前，仰头大喊，口型清晰真挚：“干爹，儿子愿意跟你享福去！”",
        "干爹，如蒙不弃，儿子愿意跟你享福去！",
        "DRAMATIC_ZOOM",
    ),
    (
        "小老虎",
        "中景，孙公公脚步一顿惊喜回头，哈哈大笑：“哈哈哈！起来让咱家看看！”小老虎<Picture 1>忍痛站直瘦弱身板，急切拍胸脯口型同步道：“儿子有力气，还会喂马讲古！”",
        "儿子有力气，会干重活，还会喂马讲古！",
        "MEDIUM_PUSH_IN",
    ),
    (
        "小老虎",
        "近景，孙公公满意点头“那就跟着咱家走吧！”，小老虎<Picture 1>喜笑颜开连忙重重磕头，口型响亮喊出：“谢干爹！好的，干爹！”",
        "那就跟着咱家走吧！——好的，干爹！",
        "CLOSEUP_PAN",
    ),
    (
        "小老虎",
        "深情离别中景，小老虎<Picture 1>起身深深望向相依为命三年的小弟余令<Picture 2>，强挤出轻松豪迈的笑容挥了挥手，眼眶微红口型清晰道：“小弟，大哥去享福了，好好活着！”",
        "小弟，大哥去享福了，好好活着！",
        "MEDIUM_PUSH_IN",
    ),
    (
        "余令",
        "催泪特写，从未跪过人的余令<Picture 1>眼眶通红，双膝重重跪在青石板上，朝着远去的小老虎<Picture 2>郑重叩首送行，声音微颤口型清晰：“弟弟余令，给兄长送行！”",
        "弟弟余令，给兄长送行！",
        "DRAMATIC_ZOOM",
    ),
    (
        "小老虎",
        "高燃结尾大反转！余令<Picture 2>焦急追问：“哥哥，你说个大名弟弟记着！”小老虎<Picture 1>在巷口逆光回头，露出灿烂而沧桑的笑容，口型震撼清晰喊出：“记好了，哥哥我的大名叫——王承恩！”鼓点骤停留悬念。",
        "记好了，哥哥我的大名叫——王承恩！",
        "PULL_OUT_REVEAL",
    ),
]


def _prepare_portrait(src: Path, dest_name: str) -> str:
  """将官方定妆照归一化为标准 480x864 PNG 并落盘至沙箱目录。"""
  dest_dir = settings.asset_dir / "actors" / "hahaha_daming"
  dest_dir.mkdir(parents=True, exist_ok=True)
  dest = dest_dir / dest_name
  cmd = [
      settings.ffmpeg_executable,
      "-y",
      "-i",
      str(src.resolve()),
      "-vf",
      "scale=480:864:force_original_aspect_ratio=increase,crop=480:864",
      str(dest.resolve()),
  ]
  subprocess.run(cmd, shell=False, check=True, capture_output=True)
  return dest.relative_to(settings.data_dir).as_posix()


def main() -> None:
  settings.ensure_directories()
  init_db()

  yuling_png = _prepare_portrait(
      DRAMA_ROOT / r"actors\yuling\v022\review\views\yuling_front.png",
      "yuling_portrait_480x864.png",
  )
  xiaolaohu_png = _prepare_portrait(
      DRAMA_ROOT / r"actors\xiaolaohu\v004\review\views\xiaolaohu_front.png",
      "xiaolaohu_portrait_480x864.png",
  )
  tanshun_png = _prepare_portrait(
      DRAMA_ROOT / r"actors\tanshun\v007\review\views\tanshun_front.png",
      "tanshun_portrait_480x864.png",
  )

  with SessionLocal() as db:
    # 1. 注册/更新三位已审核全局演员（带定妆照，保障跨镜一致）
    actor_defs = [
        ("余令", "male", "5-7", "明末五岁瘦小男童，面容清秀干净，灰蓝补丁交领旧麻布衣，眼神异常冷静坚韧", yuling_png),
        ("小老虎", "male", "11", "明末十一岁瘦弱少年，粗布旧衣，重情重义，后名王承恩", xiaolaohu_png),
        ("谭顺", "male", "30-35", "明末锦衣卫百户，暗色飞鱼官服，腰佩绣春刀，神情克制威严", tanshun_png),
    ]
    actors = {}
    for stage_name, gender, age_range, base_prompt, portrait_rel in actor_defs:
      actor = db.execute(
          select(ActorAsset).where(ActorAsset.stage_name == stage_name)
      ).scalar_one_or_none()
      if not actor:
        actor = ActorAsset(
            stage_name=stage_name,
            gender=gender,
            age_range=age_range,
            base_prompt=base_prompt,
            portrait_path=portrait_rel,
            turnaround_front_path=portrait_rel,
            tts_provider="cosyvoice2",
            tts_voice_id=f"cosy_{stage_name}_v1",
            model_3d_format="glb",
            license_type="COMMERCIAL_OWNED",
            commercial_license_note="《哈哈哈，大明》已审核正式数字艺人资产",
        )
        db.add(actor)
        db.flush()
      else:
        actor.base_prompt = base_prompt
        actor.portrait_path = portrait_rel
        actor.turnaround_front_path = portrait_rel
      actors[stage_name] = actor

    # 2. 创建/获取短剧项目与第 1 集（120秒完整正片）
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
    for role_name, is_lead in [("余令", True), ("小老虎", False), ("谭顺", False)]:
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
            Episode.project_id == proj.id, Episode.episode_number == 2
        )
    ).scalar_one_or_none()
    if not ep:
      ep = Episode(
          project_id=proj.id,
          episode_number=2,
          title="第 1 章《干爹》120 秒完整正片（24 镜全口型同步）",
      )
      db.add(ep)
      db.flush()
    else:
      # 清理旧分镜和未完成队列任务，确保幂等重跑
      for old_s in db.execute(select(Shot).where(Shot.episode_id == ep.id)).scalars().all():
        db.delete(old_s)
      for old_t in db.execute(select(RenderTask).where(RenderTask.episode_id == ep.id)).scalars().all():
        db.delete(old_t)
      db.flush()

    # 3. 写入全部 24 个 5 秒分镜（合计 120 秒）并按序压入持久化 GPU 集群队列
    created_shots = []
    for idx, (role_name, action_desc, dialogue, cam) in enumerate(CHAPTER_1_SHOTS, start=1):
      shot = Shot(
          episode_id=ep.id,
          sequence_order=idx,
          cast_id=cast_map[role_name].id,
          render_engine="COMFYUI_MINIMAX_H3",
          is_golden_3s=(idx <= 2),
          dialogue_text=dialogue,
          action_prompt=f"{SCENE_STYLE}\n{action_desc}",
          camera_preset=cam,
          max_duration_sec=5.0,
          status="QUEUED",
      )
      db.add(shot)
      db.flush()
      created_shots.append(shot)

      gpu_queue.enqueue(
          db,
          task_type="RENDER_SHOT",
          shot_id=shot.id,
          episode_id=ep.id,
          priority=10 + idx,  # 严格按分镜 1..24 顺序派发
          payload={"revision": 1, "episode_120s_batch": True},
      )

    # 追加最终 120 秒整集商业母带自动合成任务（priority=500，等 24 镜全部完成后自动执行）
    gpu_queue.enqueue(
        db,
        task_type="COMPOSE_EPISODE",
        episode_id=ep.id,
        priority=500,
        payload={
            "enable_ai_watermark": True,
            "trim_silence_frames": False,  # 保留 H3 每镜完整口型首字发音
            "enable_audio_ducking": True,
        },
    )
    db.commit()

    # 4. 导出标准 Toonflow 无限画布 JSON
    ep_full = db.execute(
        select(Episode)
        .options(
            joinedload(Episode.shots)
            .joinedload(Shot.cast)
            .joinedload(ProjectActorCast.actor)
        )
        .where(Episode.id == ep.id)
    ).unique().scalar_one()
    canvas = export_episode_to_toonflow_canvas(ep_full, list(ep_full.shots))
    canvas_path = settings.data_dir / "hahaha_daming_ch01_120s_toonflow_canvas.json"
    canvas_path.write_text(
        json.dumps(canvas, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"READY_120S: episode_id={ep.id} | shots={len(created_shots)} (120s) | canvas={canvas_path}")


if __name__ == "__main__":
  main()
