"""Blender 4.5+ 后台无头自动化渲染驱动脚本。

运行方式（由后端 BlenderHeadlessAdapter 自动调度）：
  blender --background [template.blend] --disable-autoexec \
      --python driver_script.py -- /path/to/config.json

核心功能：
1. 自动兼容 Blender 4.5 (`BLENDER_EEVEE_NEXT`) 与旧版 (`BLENDER_EEVEE`) 引擎。
2. 强制配置竖屏 1080x1920、30fps、H.264 MP4 输出（或单帧 PNG 首帧构图导出）。
3. 自动导入演员 `.vrm` / `.fbx` 绑定模型（若测试环境暂未提供模型则生成风格化替身）。
4. 自动加载 `.bvh` 动作文件、配置三渲二（Toon Shader）与三点商业布光。
5. 根据运镜预设（推/拉/摇/移）自动打关键帧生成平滑电影运镜动画。
"""

import json
import math
from pathlib import Path
import sys

import bpy  # type: ignore
from mathutils import Vector  # type: ignore


def _parse_config_path() -> Path:
  """解析 `--` 之后传入的 JSON 配置文件路径。"""
  if "--" not in sys.argv:
    raise RuntimeError("缺少 `-- <config.json>` 参数")
  idx = sys.argv.index("--")
  if idx + 1 >= len(sys.argv):
    raise RuntimeError("`--` 后未提供配置文件路径")
  return Path(sys.argv[idx + 1])


def _configure_render_engine(scene: "bpy.types.Scene", cfg: dict) -> None:
  """配置 Eevee Next / Eevee 引擎与 1080x1920 竖屏输出参数。"""
  available_engines = {
      item.identifier
      for item in scene.render.bl_rna.properties["engine"].enum_items
  }
  if "BLENDER_EEVEE_NEXT" in available_engines:
    scene.render.engine = "BLENDER_EEVEE_NEXT"
  else:
    scene.render.engine = "BLENDER_EEVEE"

  # 针对 8GB 消费级显卡优化 Eevee 采样数，兼顾漫剧质感与渲染速度
  if hasattr(scene, "eevee"):
    if hasattr(scene.eevee, "taa_render_samples"):
      scene.eevee.taa_render_samples = 32

  scene.render.resolution_x = int(cfg.get("width", 1080))
  scene.render.resolution_y = int(cfg.get("height", 1920))
  scene.render.resolution_percentage = 100
  scene.render.fps = int(cfg.get("fps", 30))

  duration_sec = float(cfg.get("duration_sec", 2.8))
  total_frames = max(1, int(round(duration_sec * scene.render.fps)))
  scene.frame_start = 1
  scene.frame_end = total_frames

  output_path = str(cfg["output_path"])
  render_mode = str(cfg.get("render_mode", "VIDEO")).upper()
  scene.render.filepath = output_path

  if render_mode == "KEYFRAME":
    scene.render.image_settings.file_format = "PNG"
  else:
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.constant_rate_factor = "HIGH"
    scene.render.ffmpeg.ffmpeg_preset = "GOOD"
    scene.render.ffmpeg.gopsize = 15


def _clear_default_scene() -> None:
  """清理空白启动场景中的默认立方体，保留环境干净。"""
  bpy.ops.object.select_all(action="SELECT")
  bpy.ops.object.delete(use_global=False)


def _setup_three_point_lighting() -> None:
  """建立明末雨夜灰蓝 + 灯笼暖黄商业三点布光与暗色地面/背景。"""
  world = bpy.context.scene.world
  if not world:
    world = bpy.data.worlds.new("DramaWorld")
    bpy.context.scene.world = world
  world.use_nodes = True
  bg = world.node_tree.nodes.get("Background")
  if bg:
    # 雨后灰蓝暗夜环境色
    bg.inputs["Color"].default_value = (0.04, 0.06, 0.11, 1.0)
    bg.inputs["Strength"].default_value = 0.7

  # 添加低反光湿润青石地面
  bpy.ops.mesh.primitive_plane_add(size=16.0, location=(0.0, 0.0, 0.0))
  floor = bpy.context.active_object
  floor.name = "AlleyFloor"
  floor_mat = bpy.data.materials.new("AlleyFloorMat")
  floor_mat.use_nodes = True
  bsdf = floor_mat.node_tree.nodes.get("Principled BSDF")
  if bsdf:
    bsdf.inputs["Base Color"].default_value = (0.06, 0.07, 0.09, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.35
  floor.data.materials.append(floor_mat)

  lights = [
      ("KeyLight_Lantern", "AREA", (2.2, -2.2, 2.6), (1.0, 0.80, 0.55), 320.0),
      ("FillLight_RainBlue", "AREA", (-2.5, -1.8, 2.0), (0.55, 0.72, 1.0), 140.0),
      ("RimLight_Gold", "SPOT", (0.2, 2.6, 2.8), (1.0, 0.86, 0.65), 280.0),
  ]
  for name, light_type, loc, color, energy in lights:
    light_data = bpy.data.lights.new(name=name, type=light_type)
    light_data.energy = energy
    light_data.color = color
    light_obj = bpy.data.objects.new(name=name, object_data=light_data)
    bpy.context.collection.objects.link(light_obj)
    light_obj.location = loc
    direction = (0.0 - loc[0], 0.0 - loc[1], 1.25 - loc[2])
    rot_quat = Vector(direction).to_track_quat("-Z", "Y")
    light_obj.rotation_euler = rot_quat.to_euler()


def _apply_toon_shader(obj: "bpy.types.Object", base_rgba=(0.85, 0.65, 0.60, 1.0)) -> None:
  """为网格对象应用三渲二（Toon Shader：Diffuse -> ShaderToRGB -> Constant ColorRamp）。"""
  if obj.type != "MESH":
    return
  mat = bpy.data.materials.new(name=f"Toon_{obj.name}")
  mat.use_nodes = True
  nodes = mat.node_tree.nodes
  links = mat.node_tree.links
  nodes.clear()

  out_node = nodes.new(type="ShaderNodeOutputMaterial")
  diffuse = nodes.new(type="ShaderNodeBsdfDiffuse")
  diffuse.inputs["Color"].default_value = base_rgba
  s2rgb = nodes.new(type="ShaderNodeShaderToRGB")
  ramp = nodes.new(type="ShaderNodeValToRGB")
  ramp.color_ramp.interpolation = "CONSTANT"
  ramp.color_ramp.elements[0].position = 0.0
  ramp.color_ramp.elements[0].color = (
      base_rgba[0] * 0.45,
      base_rgba[1] * 0.45,
      base_rgba[2] * 0.52,
      1.0,
  )
  ramp.color_ramp.elements[1].position = 0.42
  ramp.color_ramp.elements[1].color = base_rgba

  links.new(diffuse.outputs["BSDF"], s2rgb.inputs["Shader"])
  links.new(s2rgb.outputs["Color"], ramp.inputs["Fac"])
  links.new(ramp.outputs["Color"], out_node.inputs["Surface"])

  if obj.data.materials:
    obj.data.materials[0] = mat
  else:
    obj.data.materials.append(mat)


def _load_actor_model(cfg: dict) -> "bpy.types.Object":
  """加载全局演员库中的 3D 模型（.fbx / .vrm），若不存在则创建风格化测试替身。"""
  model_path = cfg.get("model_3d_path", "")
  model_fmt = str(cfg.get("model_3d_format", "vrm")).lower()
  imported_objs = []

  if model_path and Path(model_path).exists():
    before = set(bpy.data.objects)
    if model_fmt == "fbx":
      bpy.ops.import_scene.fbx(filepath=model_path)
    elif model_fmt == "vrm" and hasattr(bpy.ops.import_scene, "vrm"):
      bpy.ops.import_scene.vrm(filepath=model_path)
    elif model_path.lower().endswith((".glb", ".gltf")):
      bpy.ops.import_scene.gltf(filepath=model_path)
    imported_objs = [o for o in bpy.data.objects if o not in before]

  if imported_objs:
    root_obj = imported_objs[0]
  else:
    # 未配置外部模型时的风格化角色占位（便于验证渲染管线与灯光构图）
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.22, location=(0.0, 0.0, 1.55))
    head = bpy.context.active_object
    head.name = "Actor_Head_Proxy"
    bpy.ops.mesh.primitive_cylinder_add(
        radius=0.28, depth=0.95, location=(0.0, 0.0, 0.85)
    )
    body = bpy.context.active_object
    body.name = "Actor_Body_Proxy"
    imported_objs = [head, body]
    root_obj = head

  if cfg.get("use_toon_shader", True):
    for obj in imported_objs:
      if obj.type == "MESH" and not obj.data.materials:
        _apply_toon_shader(obj)

  # 加载可选 BVH 动作库
  bvh_path = cfg.get("bvh_motion_path", "")
  if bvh_path and Path(bvh_path).exists():
    bpy.ops.import_anim.bvh(filepath=bvh_path)

  return root_obj


def _compute_actor_focus_center(actor_objs: list) -> tuple[float, float, float, float]:
  """计算导入 3D 角色的世界包围盒中心与身高，确保竖屏相机精准对焦。"""
  min_x = min_y = min_z = 1e9
  max_x = max_y = max_z = -1e9
  found = False
  for obj in actor_objs:
    if obj.type != "MESH":
      continue
    for corner in obj.bound_box:
      wc = obj.matrix_world @ Vector(corner)
      min_x, max_x = min(min_x, wc.x), max(max_x, wc.x)
      min_y, max_y = min(min_y, wc.y), max(max_y, wc.y)
      min_z, max_z = min(min_z, wc.z), max(max_z, wc.z)
      found = True
  if not found:
    return (0.0, 0.0, 1.35, 1.7)
  height = max(0.5, max_z - min_z)
  cx = (min_x + max_x) * 0.5
  cy = (min_y + max_y) * 0.5
  # 竖屏短剧构图聚焦于人物胸口至头部位置 (约 68% 身高处)
  cz = min_z + height * 0.68
  return (cx, cy, cz, height)


def _setup_camera_animation(
    scene: "bpy.types.Scene", cfg: dict, actor_objs: list
) -> None:
  """配置竖屏构图相机并根据角色包围盒 + 运镜预设生成平滑推/拉/摇/移关键帧。"""
  cam_data = bpy.data.cameras.new(name="MainCamera")
  cam_data.lens = 50.0
  cam_obj = bpy.data.objects.new(name="MainCamera", object_data=cam_data)
  bpy.context.collection.objects.link(cam_obj)
  scene.camera = cam_obj

  cx, cy, cz, height = _compute_actor_focus_center(actor_objs)
  target = Vector((cx, cy, cz))
  dist = max(1.6, height * 1.45)

  preset = str(cfg.get("camera_preset", "MEDIUM_PUSH_IN")).upper()
  start_frame = scene.frame_start
  end_frame = scene.frame_end

  presets = {
      "MEDIUM_PUSH_IN": (
          (cx, cy - dist * 1.25, cz - 0.05),
          (cx, cy - dist * 0.85, cz + 0.04),
      ),
      "CLOSEUP_PAN": (
          (cx - 0.30, cy - dist * 0.85, cz + 0.06),
          (cx + 0.30, cy - dist * 0.85, cz + 0.06),
      ),
      "DRAMATIC_ZOOM": (
          (cx + 0.18, cy - dist * 1.35, cz - 0.12),
          (cx, cy - dist * 0.72, cz + 0.08),
      ),
      "PULL_OUT_REVEAL": (
          (cx, cy - dist * 0.85, cz + 0.05),
          (cx, cy - dist * 1.55, cz - 0.05),
      ),
  }
  start_loc, end_loc = presets.get(preset, presets["MEDIUM_PUSH_IN"])

  cam_obj.location = start_loc
  cam_obj.rotation_euler = (target - Vector(start_loc)).to_track_quat("-Z", "Y").to_euler()
  cam_obj.keyframe_insert(data_path="location", frame=start_frame)
  cam_obj.keyframe_insert(data_path="rotation_euler", frame=start_frame)

  cam_obj.location = end_loc
  cam_obj.rotation_euler = (target - Vector(end_loc)).to_track_quat("-Z", "Y").to_euler()
  cam_obj.keyframe_insert(data_path="location", frame=end_frame)
  cam_obj.keyframe_insert(data_path="rotation_euler", frame=end_frame)


def _setup_combat_vfx_geometry(
    scene: "bpy.types.Scene", cfg: dict
) -> int:
  """根据打斗特效预设生成 3D 空间透视特效（剑气弧光 + 地面冲击波环 + 命中爆闪光源）。

  所有特效均为真实 3D 几何体与实时光源，可直接照亮地面与角色，彻底消除二维贴纸感。
  返回命中爆发关键帧号（供 KEYFRAME 模式定格导出最炫一帧）。
  """
  preset = str(cfg.get("vfx_preset") or "NONE").upper()
  if preset == "NONE":
    return 1

  fps = int(scene.render.fps or 30)
  total_frames = max(1, int(scene.frame_end))
  impact_sec = float(cfg.get("vfx_impact_time_sec") or 0.0)
  impact_frame = (
      int(round(impact_sec * fps))
      if impact_sec > 0.0
      else max(2, int(round(total_frames * 0.55)))
  )
  impact_frame = max(2, min(total_frames - 1, impact_frame))

  # 按特效档位配置能量主色与爆发强度
  palette = {
      "IMPACT_LIGHT": ((1.0, 0.72, 0.25, 1.0), 14.0, 600.0),
      "IMPACT_HEAVY": ((1.0, 0.35, 0.08, 1.0), 26.0, 1400.0),
      "ULTIMATE_FLASH": ((0.25, 0.85, 1.0, 1.0), 42.0, 2600.0),
      "SPEED_SLASH": ((0.92, 0.96, 1.0, 1.0), 30.0, 1600.0),
  }
  color_rgba, emit_strength, flash_energy = palette.get(
      preset, ((1.0, 0.6, 0.2, 1.0), 18.0, 900.0)
  )

  # 1. 创建自发光能量材质
  vfx_mat = bpy.data.materials.new(name=f"CombatVFXMat_{preset}")
  vfx_mat.use_nodes = True
  nt = vfx_mat.node_tree
  nt.nodes.clear()
  out_node = nt.nodes.new("ShaderNodeOutputMaterial")
  emit_node = nt.nodes.new("ShaderNodeEmission")
  emit_node.inputs["Color"].default_value = color_rgba
  emit_node.inputs["Strength"].default_value = emit_strength
  nt.links.new(emit_node.outputs["Emission"], out_node.inputs["Surface"])

  # 2. 地面扩散冲击波环（Shockwave Ring）
  bpy.ops.mesh.primitive_torus_add(
      major_radius=0.35,
      minor_radius=0.035,
      location=(0.0, 0.0, 0.08),
  )
  ring = bpy.context.active_object
  ring.name = "CombatShockwaveRing"
  ring.data.materials.append(vfx_mat)
  ring.scale = (0.01, 0.01, 0.01)
  ring.keyframe_insert(data_path="scale", frame=max(1, impact_frame - 1))
  ring.scale = (1.2, 1.2, 0.6)
  ring.keyframe_insert(data_path="scale", frame=impact_frame + 2)
  ring.scale = (4.8, 4.8, 0.05)
  ring.keyframe_insert(data_path="scale", frame=min(total_frames, impact_frame + 12))

  # 3. 空间斩击弧光（Slash Arc）
  if preset in ("SPEED_SLASH", "ULTIMATE_FLASH", "IMPACT_HEAVY"):
    bpy.ops.mesh.primitive_torus_add(
        major_radius=1.15,
        minor_radius=0.025,
        location=(0.0, -0.25, 1.18),
        rotation=(math.radians(65), math.radians(-22), math.radians(15)),
    )
    arc = bpy.context.active_object
    arc.name = "CombatSlashArc"
    arc.data.materials.append(vfx_mat)
    arc.scale = (0.01, 0.01, 0.01)
    arc.keyframe_insert(data_path="scale", frame=max(1, impact_frame - 2))
    arc.scale = (1.35, 1.35, 0.25)
    arc.keyframe_insert(data_path="scale", frame=impact_frame)
    arc.scale = (0.01, 0.01, 0.01)
    arc.keyframe_insert(data_path="scale", frame=min(total_frames, impact_frame + 6))

  # 4. 命中瞬间高能环境爆闪光源（实时照亮角色与地面反光）
  flash_data = bpy.data.lights.new(name="CombatImpactFlash", type="POINT")
  flash_data.color = color_rgba[:3]
  flash_data.energy = 0.0
  flash_obj = bpy.data.objects.new(name="CombatImpactFlash", object_data=flash_data)
  bpy.context.collection.objects.link(flash_obj)
  flash_obj.location = (0.0, -0.6, 1.15)
  flash_data.keyframe_insert(data_path="energy", frame=max(1, impact_frame - 1))
  flash_data.energy = flash_energy
  flash_data.keyframe_insert(data_path="energy", frame=impact_frame)
  flash_data.energy = 0.0
  flash_data.keyframe_insert(data_path="energy", frame=min(total_frames, impact_frame + 5))
  return impact_frame


def main() -> None:
  """无头驱动脚本主入口。"""
  cfg_path = _parse_config_path()
  cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

  scene = bpy.context.scene
  _clear_default_scene()
  _configure_render_engine(scene, cfg)
  _setup_three_point_lighting()
  before_actor = set(bpy.data.objects)
  _load_actor_model(cfg)
  actor_objs = [o for o in bpy.data.objects if o not in before_actor]
  _setup_camera_animation(scene, cfg, actor_objs)
  impact_frame = _setup_combat_vfx_geometry(scene, cfg)

  render_mode = str(cfg.get("render_mode", "VIDEO")).upper()
  if render_mode == "KEYFRAME":
    scene.frame_set(impact_frame)
    bpy.ops.render.render(write_still=True)
  else:
    bpy.ops.render.render(animation=True)


if __name__ == "__main__":
  main()
