/** 后端 REST API 客户端封装。 */

import type {
  ActorAsset,
  Episode,
  GPUWorkerNode,
  Project,
  ProjectActorCast,
  ProjectCharacter,
  RenderEngine,
  RenderTask,
  Shot,
} from '../types';

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!resp.ok) {
    let message = `HTTP ${resp.status}`;
    try {
      const errBody = await resp.json();
      message = errBody.detail || JSON.stringify(errBody);
    } catch {
      // 忽略非 JSON 响应体
    }
    throw new Error(message);
  }
  if (resp.status === 204) {
    return undefined as T;
  }
  return (await resp.json()) as T;
}

export const api = {
  // === 全局演员经纪库 (Actor Hub) ===
  listActors: (keyword = '') =>
    request<ActorAsset[]>(
      `/api/actors${keyword ? `?keyword=${encodeURIComponent(keyword)}` : ''}`,
    ),
  createActor: (payload: Partial<ActorAsset>) =>
    request<ActorAsset>('/api/actors', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateActor: (id: string, payload: Partial<ActorAsset>) =>
    request<ActorAsset>(`/api/actors/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteActor: (id: string) =>
    request<void>(`/api/actors/${id}`, { method: 'DELETE' }),
  exportActorBundle: () => request<Record<string, unknown>>('/api/actors/export/bundle'),
  importActorBundle: (bundle: unknown, overwrite = false) =>
    request<{ created: number; updated: number; skipped: number }>(
      `/api/actors/import/bundle?overwrite_existing=${overwrite}`,
      { method: 'POST', body: JSON.stringify(bundle) },
    ),
  uploadActorFile: async (actorId: string, slot: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    const resp = await fetch(
      `/api/actors/${actorId}/upload?slot=${encodeURIComponent(slot)}`,
      { method: 'POST', body: form },
    );
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `上传失败 (${resp.status})`);
    }
    return resp.json();
  },

  // === 项目、选角换装与分镜工作台 ===
  listProjects: () => request<Project[]>('/api/projects'),
  createProject: (payload: Partial<Project>) =>
    request<Project>('/api/projects', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listCharacters: (projectId: string) =>
    request<ProjectCharacter[]>(`/api/projects/${projectId}/characters`),
  listCasts: (projectId: string) =>
    request<ProjectActorCast[]>(`/api/projects/${projectId}/casts`),
  bindCast: (projectId: string, payload: Partial<ProjectActorCast>) =>
    request<ProjectActorCast>(`/api/projects/${projectId}/casts`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateCast: (
    projectId: string,
    castId: string,
    payload: Partial<ProjectActorCast>,
  ) =>
    request<ProjectActorCast>(`/api/projects/${projectId}/casts/${castId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteCast: (projectId: string, castId: string) =>
    request<void>(`/api/projects/${projectId}/casts/${castId}`, {
      method: 'DELETE',
    }),
  listEpisodes: (projectId: string) =>
    request<Episode[]>(`/api/projects/${projectId}/episodes`),
  createEpisode: (projectId: string, payload: Partial<Episode>) =>
    request<Episode>(`/api/projects/${projectId}/episodes`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listShots: (episodeId: string) =>
    request<Shot[]>(`/api/projects/episodes/${episodeId}/shots`),
  createShot: (episodeId: string, payload: Partial<Shot>) =>
    request<Shot>(`/api/projects/episodes/${episodeId}/shots`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateShot: (shotId: string, payload: Partial<Shot>) =>
    request<Shot>(`/api/projects/shots/${shotId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  renderShot: (shotId: string) =>
    request<RenderTask>(`/api/projects/shots/${shotId}/render`, {
      method: 'POST',
    }),
  getCombatAssetLibrary: () =>
    request<{
      motions: { name: string; filename: string; path: string }[];
      sfx: { name: string; filename: string; path: string }[];
      preset_default_sfx: Record<string, string>;
      preset_default_bvh: Record<string, string>;
    }>('/api/projects/assets/library'),
  generateShotVfxKeyframe: (shotId: string) =>
    request<{
      shot_id: string;
      keyframe_image_path: string;
      vfx_preset: string;
      bvh_motion_path: string;
      sfx_path: string;
    }>(`/api/projects/shots/${shotId}/generate-vfx-keyframe`, {
      method: 'POST',
    }),
  rerollShot: (
    shotId: string,
    payload: {
      render_engine?: RenderEngine;
      seed?: number;
      override_prompt?: string;
      auto_recompose_episode?: boolean;
    },
  ) =>
    request<RenderTask>(`/api/projects/shots/${shotId}/reroll`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  renderEpisodeAll: (episodeId: string) =>
    request<RenderTask[]>(`/api/projects/episodes/${episodeId}/render-all`, {
      method: 'POST',
    }),
  composeEpisode: (
    episodeId: string,
    payload: {
      enable_ai_watermark?: boolean;
      trim_silence_frames?: boolean;
      enable_audio_ducking?: boolean;
    },
  ) =>
    request<RenderTask>(`/api/projects/episodes/${episodeId}/compose`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // === 官方 Antigravity Python SDK 小说一键拆镜 ===
  breakdownNovel: (
    episodeId: string,
    payload: {
      novel_text: string;
      target_shot_count?: number;
      prefer_h3_engine?: RenderEngine;
    },
  ) =>
    request<Shot[]>(`/api/projects/episodes/${episodeId}/breakdown-novel`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // === Toonflow-app 上游无限画布双向桥接 ===
  importToonflowCanvas: (episodeId: string, canvasJson: unknown) =>
    request<Shot[]>(`/api/toonflow/episodes/${episodeId}/import-canvas`, {
      method: 'POST',
      body: JSON.stringify(canvasJson),
    }),
  exportToonflowCanvas: (episodeId: string) =>
    request<Record<string, unknown>>(
      `/api/toonflow/episodes/${episodeId}/export-canvas`,
    ),

  // === 单卡串行 FIFO 队列与显存守护 ===
  listTasks: () => request<RenderTask[]>('/api/tasks?limit=50'),
  cancelTask: (taskId: string) =>
    request<RenderTask>(`/api/tasks/${taskId}/cancel`, { method: 'POST' }),
  retryTask: (taskId: string) =>
    request<RenderTask>(`/api/tasks/${taskId}/retry`, { method: 'POST' }),
  freeVram: () =>
    request<{ freed: boolean }>('/api/tasks/vram/free', { method: 'POST' }),

  // === 异地/多卡 8GB GPU 算力节点池 ===
  listNodes: () => request<GPUWorkerNode[]>('/api/nodes'),
  createNode: (payload: {
    name: string;
    base_url: string;
    api_token?: string;
    gpu_tier?: string;
    priority?: number;
  }) =>
    request<GPUWorkerNode>('/api/nodes', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateNode: (nodeId: string, payload: Partial<GPUWorkerNode>) =>
    request<GPUWorkerNode>(`/api/nodes/${nodeId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteNode: (nodeId: string) =>
    request<void>(`/api/nodes/${nodeId}`, { method: 'DELETE' }),
  probeAllNodes: () =>
    request<{ total: number; online: number }>('/api/nodes/probe-all', {
      method: 'POST',
    }),

  // === 通用多风格 Skill、小说抽角、定妆照与关键帧两段式锁脸 ===
  getSkillsCatalog: () =>
    request<{
      styles: Array<{ style_key: string; display_name: string; visual_style_lock: string }>;
      discovered_skills: Record<string, string[]>;
    }>('/api/projects/skills/catalog'),

  extractProjectCharacters: (projectId: string, novelText: string) =>
    request<{
      project_id: string;
      style_key: string;
      loaded_skills: string[];
      created_actors: number;
      created_casts: number;
      characters: Array<{ role_name: string; actor_id: string; cast_id: string }>;
    }>(`/api/projects/${projectId}/extract-characters`, {
      method: 'POST',
      body: JSON.stringify({ novel_text: novelText, auto_create: true }),
    }),

  generateShotKeyframe: (shotId: string) =>
    request<{
      shot_id: string;
      status: string;
      image_path: string;
      positive_prompt: string;
      message: string;
    }>(`/api/projects/shots/${shotId}/generate-keyframe`, {
      method: 'POST',
    }),

  uploadShotKeyframe: async (shotId: string, file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    const resp = await fetch(`/api/projects/shots/${shotId}/upload-keyframe`, {
      method: 'POST',
      body: formData,
    });
    if (!resp.ok) {
      const text = await resp.text();
      throw new Error(text || `上传失败: ${resp.status}`);
    }
    return (await resp.json()) as { shot_id: string; keyframe_image_path: string };
  },
};
