/** 全局前端类型定义，与 FastAPI Pydantic Schema 一一对应。 */

export type RenderEngine =
  | 'BLENDER_EEVEE'
  | 'COMFYUI_WAN_I2V'
  | 'COMFYUI_MINIMAX_H3'
  | 'COMFYUI_LIVEPORTRAIT';

export type VfxPreset =
  | 'NONE'
  | 'IMPACT_LIGHT'
  | 'IMPACT_HEAVY'
  | 'ULTIMATE_FLASH'
  | 'SPEED_SLASH';

export type TtsProvider =
  | 'cosyvoice2'
  | 'fish_speech'
  | 'kokoro'
  | 'custom_commercial';

export interface ActorAsset {
  id: string;
  stage_name: string;
  gender: string;
  age_range: string;
  base_prompt: string;
  negative_prompt: string;
  portrait_path: string;
  turnaround_front_path: string;
  turnaround_side_path: string;
  turnaround_back_path: string;
  expression_sheet_path: string;
  lora_path: string;
  lora_trigger_word: string;
  lora_weight: number;
  tts_provider: TtsProvider;
  tts_voice_id: string;
  model_3d_path: string;
  model_3d_format: 'vrm' | 'fbx';
  license_type: string;
  license_warning?: string;
  commercial_license_note: string;
  created_at: string;
  updated_at: string;
}

export interface Project {
  id: string;
  title: string;
  genre: string;
  aspect_ratio: string;
  target_width: number;
  target_height: number;
  target_fps: number;
  enable_ai_watermark: boolean;
  watermark_text: string;
  created_at: string;
}

export interface ProjectCharacter {
  id: string;
  project_id: string;
  canonical_name: string;
  bio: string;
  is_lead: boolean;
  created_at: string;
  variants: ProjectActorCast[];
}

export interface ProjectActorCast {
  id: string;
  project_id: string;
  character_id?: string | null;
  actor_id: string;
  role_name: string;
  age_stage?: string;
  outfit_name?: string;
  voice_override_id?: string;
  is_default_variant?: boolean;
  role_description: string;
  outfit_override_prompt: string;
  outfit_ref_image_path: string;
  hair_ref_image_path: string;
  material_override_json: string;
  is_lead: boolean;
  actor?: ActorAsset;
}

export interface Episode {
  id: string;
  project_id: string;
  episode_number: number;
  title: string;
  bgm_path: string;
  final_video_path: string;
  status: string;
  created_at: string;
}

export interface Shot {
  id: string;
  episode_id: string;
  sequence_order: number;
  cast_id: string | null;
  secondary_cast_ids_json?: string;
  render_engine: RenderEngine;
  vfx_preset?: VfxPreset;
  vfx_impact_time_sec?: number;
  is_golden_3s: boolean;
  chain_from_prev?: boolean;
  dialogue_text: string;
  action_prompt: string;
  bvh_motion_path: string;
  camera_preset: string;
  max_duration_sec: number;
  keyframe_image_path: string;
  raw_video_path: string;
  upscaled_video_path: string;
  audio_tts_path: string;
  sfx_path: string;
  revision: number;
  status: string;
  cast?: ProjectActorCast | null;
}

export interface RenderTask {
  id: string;
  shot_id: string | null;
  episode_id: string | null;
  task_type: string;
  priority: number;
  status: string;
  progress: number;
  error_message: string;
  retry_count: number;
  payload_json: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface GPUWorkerNode {
  id: string;
  name: string;
  base_url: string;
  gpu_tier: string;
  priority: number;
  is_local: boolean;
  enabled: boolean;
  status: string;
  last_vram_free_mb: number;
  last_error: string;
  last_checked_at: string | null;
}
