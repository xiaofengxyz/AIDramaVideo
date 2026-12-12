/**
 * 商业短剧制片与分镜工作台（StoryboardWorkbench）。
 * 核心能力：
 * 1. 创建短剧项目（含红果 AI 合规水印开关）与分集；
 * 2. 剧组选角与换装/改名覆写（ProjectActorCast）；
 * 3. 分镜一键指派全局演员、切换混合渲染引擎（分支 A Blender / 分支 B ComfyUI）、标记黄金前3秒；
 * 4. 单镜头独立局部重抽（防废片拦截）与整集商业母带合成。
 */

import React, { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type {
  ActorAsset,
  Episode,
  Project,
  ProjectActorCast,
  RenderEngine,
  Shot,
} from '../types';

export const StoryboardWorkbench: React.FC = () => {
  const [actors, setActors] = useState<ActorAsset[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>('');
  const [casts, setCasts] = useState<ProjectActorCast[]>([]);
  const [episodes, setEpisodes] = useState<Episode[]>([]);
  const [selectedEpisodeId, setSelectedEpisodeId] = useState<string>('');
  const [shots, setShots] = useState<Shot[]>([]);
  const [motionLibrary, setMotionLibrary] = useState<
    { name: string; filename: string; path: string }[]
  >([]);
  const [sfxLibrary, setSfxLibrary] = useState<
    { name: string; filename: string; path: string }[]
  >([]);
  const [presetDefaultSfx, setPresetDefaultSfx] = useState<
    Record<string, string>
  >({});
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const toonflowInputRef = useRef<HTMLInputElement>(null);

  // 新建项目表单
  const [newProjectTitle, setNewProjectTitle] = useState('');
  const [enableWatermark, setEnableWatermark] = useState(true);

  // 新建选角换装表单（支持同角色多年龄段换演员与多套服装造型）
  const [castActorId, setCastActorId] = useState('');
  const [castRoleName, setCastRoleName] = useState('');
  const [castAgeStage, setCastAgeStage] = useState('默认');
  const [castOutfitName, setCastOutfitName] = useState('常服');
  const [castOutfitPrompt, setCastOutfitPrompt] = useState('');

  // 新建分镜表单
  const [shotCastId, setShotCastId] = useState('');
  const [shotEngine, setShotEngine] = useState<RenderEngine>('BLENDER_EEVEE');
  const [shotVfxPreset, setShotVfxPreset] = useState<Shot['vfx_preset']>('NONE');
  const [shotGolden3s, setShotGolden3s] = useState(false);
  const [shotDuration, setShotDuration] = useState(2.5);
  const [shotDialogue, setShotDialogue] = useState('');
  const [shotAction, setShotAction] = useState('');

  // Antigravity SDK 小说一键拆镜表单
  const [novelText, setNovelText] = useState('');
  const [novelShotCount, setNovelShotCount] = useState(6);
  const [breakingDown, setBreakingDown] = useState(false);

  const bootstrap = async () => {
    try {
      const [actorList, projList, assetLib] = await Promise.all([
        api.listActors(),
        api.listProjects(),
        api.getCombatAssetLibrary().catch(() => ({
          motions: [],
          sfx: [],
          preset_default_sfx: {},
          preset_default_bvh: {},
        })),
      ]);
      setActors(actorList);
      setProjects(projList);
      setMotionLibrary(assetLib.motions || []);
      setSfxLibrary(assetLib.sfx || []);
      setPresetDefaultSfx(assetLib.preset_default_sfx || {});
      if (projList.length > 0 && !selectedProjectId) {
        setSelectedProjectId(projList[0].id);
      }
    } catch (e) {
      setError((e as Error).message);
    }
  };

  useEffect(() => {
    void bootstrap();
  }, []);

  useEffect(() => {
    if (!selectedProjectId) return;
    const loadProjectContext = async () => {
      try {
        const [castList, epList] = await Promise.all([
          api.listCasts(selectedProjectId),
          api.listEpisodes(selectedProjectId),
        ]);
        setCasts(castList);
        setEpisodes(epList);
        if (epList.length > 0) {
          setSelectedEpisodeId(epList[0].id);
        } else {
          setSelectedEpisodeId('');
          setShots([]);
        }
      } catch (e) {
        setError((e as Error).message);
      }
    };
    void loadProjectContext();
  }, [selectedProjectId]);

  useEffect(() => {
    if (!selectedEpisodeId) return;
    const loadShots = async () => {
      try {
        setShots(await api.listShots(selectedEpisodeId));
      } catch (e) {
        setError((e as Error).message);
      }
    };
    void loadShots();
  }, [selectedEpisodeId]);

  const handleCreateProject = async () => {
    if (!newProjectTitle.trim()) return;
    try {
      setError('');
      const created = await api.createProject({
        title: newProjectTitle.trim(),
        enable_ai_watermark: enableWatermark,
      });
      setNewProjectTitle('');
      setProjects((prev) => [created, ...prev]);
      setSelectedProjectId(created.id);
      const ep1 = await api.createEpisode(created.id, {
        episode_number: 1,
        title: '第 1 集：开局即高燃',
      });
      setEpisodes([ep1]);
      setSelectedEpisodeId(ep1.id);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const handleBindCast = async () => {
    if (!selectedProjectId || !castActorId || !castRoleName.trim()) return;
    try {
      setError('');
      const bound = await api.bindCast(selectedProjectId, {
        actor_id: castActorId,
        role_name: castRoleName.trim(),
        age_stage: castAgeStage.trim() || '默认',
        outfit_name: castOutfitName.trim() || '常服',
        outfit_override_prompt: castOutfitPrompt.trim(),
        is_lead: casts.length === 0,
      });
      setCasts((prev) => [...prev, bound]);
      setCastOutfitPrompt('');
      setNotice(
        `已绑定角色「${bound.role_name}」[${bound.age_stage || '默认'}·${bound.outfit_name || '常服'}] ← 演员 ${bound.actor?.stage_name}`,
      );
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const handleCreateShot = async () => {
    if (!selectedEpisodeId) return;
    try {
      setError('');
      const created = await api.createShot(selectedEpisodeId, {
        sequence_order: shots.length + 1,
        cast_id: shotCastId || null,
        render_engine: shotGolden3s ? 'COMFYUI_WAN_I2V' : shotEngine,
        vfx_preset: shotVfxPreset || 'NONE',
        is_golden_3s: shotGolden3s,
        max_duration_sec: shotDuration,
        dialogue_text: shotDialogue,
        action_prompt: shotAction,
      });
      setShots((prev) => [...prev, created]);
      setShotDialogue('');
      setShotAction('');
      setShotGolden3s(false);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const handleEngineSwitch = async (shot: Shot, engine: RenderEngine) => {
    try {
      const updated = await api.updateShot(shot.id, { render_engine: engine });
      setShots((prev) => prev.map((s) => (s.id === shot.id ? updated : s)));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const handleRerollShot = async (shot: Shot) => {
    try {
      setError('');
      const task = await api.rerollShot(shot.id, {
        render_engine: shot.render_engine,
        auto_recompose_episode: false,
      });
      setNotice(
        `分镜 #${shot.sequence_order} 已触发单镜头局部重抽（高优先级插队，Task: ${task.id.slice(0, 8)}）`,
      );
      setShots(await api.listShots(selectedEpisodeId));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const currentEpisode = episodes.find((e) => e.id === selectedEpisodeId);

  return (
    <div>
      {error && <div className="error-banner">{error}</div>}
      {notice && (
        <div
          className="panel"
          style={{
            borderColor: 'rgba(34, 197, 94, 0.5)',
            background: 'rgba(34, 197, 94, 0.08)',
            padding: '10px 14px',
          }}
        >
          {notice}
        </div>
      )}

      <div className="panel">
        <div className="panel-header">
          <h2>1. 商业短剧项目与分集选择</h2>
          <div className="row">
            <select
              value={selectedProjectId}
              onChange={(e) => setSelectedProjectId(e.target.value)}
            >
              <option value="">-- 选择已有项目 --</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title} ({p.target_width}x{p.target_height}@{p.target_fps}fps)
                </option>
              ))}
            </select>
            {episodes.length > 0 && (
              <select
                value={selectedEpisodeId}
                onChange={(e) => setSelectedEpisodeId(e.target.value)}
              >
                {episodes.map((ep) => (
                  <option key={ep.id} value={ep.id}>
                    EP{ep.episode_number}: {ep.title}
                  </option>
                ))}
              </select>
            )}
            <input
              placeholder="新建短剧剧名（如：霸总重生第1季）"
              value={newProjectTitle}
              onChange={(e) => setNewProjectTitle(e.target.value)}
            />
            <label className="row muted">
              <input
                type="checkbox"
                checked={enableWatermark}
                onChange={(e) => setEnableWatermark(e.target.checked)}
              />
              AI 合规水印
            </label>
            <button className="btn primary" onClick={handleCreateProject}>
              新建短剧
            </button>
          </div>
        </div>
      </div>

      {selectedProjectId && (
        <div className="panel">
          <div className="panel-header">
            <h2>2. 剧组选角与换装覆写（换装/改名不换脸）</h2>
          </div>
          <div className="form-grid">
            <div className="field">
              <label>从全局演员库指派艺人</label>
              <select
                value={castActorId}
                onChange={(e) => setCastActorId(e.target.value)}
              >
                <option value="">-- 选择全局演员 --</option>
                {actors.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.stage_name} ({a.tts_provider} / .{a.model_3d_format})
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>本剧角色名覆盖（如：苏婉 / 沈清）</label>
              <input
                value={castRoleName}
                onChange={(e) => setCastRoleName(e.target.value)}
                placeholder="输入剧内角色名"
              />
            </div>
            <div className="field">
              <label>阶段 / 形态（年龄·变身·孕期，可绑不同演员）</label>
              <input
                value={castAgeStage}
                onChange={(e) => setCastAgeStage(e.target.value)}
                placeholder="如：少年 / 青年 / 九尾妖化 / 孕晚期"
              />
            </div>
            <div className="field">
              <label>服装造型名（同角色可建多套造型）</label>
              <input
                value={castOutfitName}
                onChange={(e) => setCastOutfitName(e.target.value)}
                placeholder="如：常服 / 宗门白袍 / 战损玄甲"
              />
            </div>
            <div className="field">
              <label>局部服装 / 发型覆写提示词</label>
              <input
                value={castOutfitPrompt}
                onChange={(e) => setCastOutfitPrompt(e.target.value)}
                placeholder="wearing white silk evening dress, updo hairstyle"
              />
            </div>
            <div className="field" style={{ justifyContent: 'flex-end' }}>
              <button className="btn primary" onClick={handleBindCast}>
                绑定进剧组
              </button>
            </div>
          </div>

          <div className="row" style={{ marginTop: 12 }}>
            {casts.map((c) => (
              <span key={c.id} className="badge primary">
                角色「{c.role_name}」[{c.age_stage || '默认'}·{c.outfit_name || '常服'}] ← 演员 {c.actor?.stage_name}
                {c.outfit_override_prompt ? ' (已换装)' : ''}
              </span>
            ))}
          </div>
        </div>
      )}

      {selectedEpisodeId && (
        <div className="panel">
          <div className="panel-header">
            <h2>
              3. 分镜混合路由编排与单镜头重抽（{currentEpisode?.title}）
            </h2>
            <div className="row">
              <button
                className="btn"
                onClick={() => toonflowInputRef.current?.click()}
              >
                导入 Toonflow 画布 JSON
              </button>
              <input
                ref={toonflowInputRef}
                type="file"
                accept=".json"
                style={{ display: 'none' }}
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  e.target.value = '';
                  if (!file || !selectedEpisodeId) return;
                  try {
                    setError('');
                    const parsed = JSON.parse(await file.text());
                    const imported = await api.importToonflowCanvas(
                      selectedEpisodeId,
                      parsed,
                    );
                    setShots((prev) => [...prev, ...imported]);
                    setNotice(
                      `成功从 Toonflow 画布导入 ${imported.length} 个分镜，已自动匹配演员与混合渲染路由！`,
                    );
                  } catch (err) {
                    setError((err as Error).message);
                  }
                }}
              />
              <button
                className="btn"
                onClick={async () => {
                  try {
                    const canvas = await api.exportToonflowCanvas(
                      selectedEpisodeId,
                    );
                    const blob = new Blob([JSON.stringify(canvas, null, 2)], {
                      type: 'application/json',
                    });
                    const url = URL.createObjectURL(blob);
                    const a = document.createElement('a');
                    a.href = url;
                    a.download = `toonflow_ep${currentEpisode?.episode_number || 1}.json`;
                    a.click();
                    URL.revokeObjectURL(url);
                  } catch (err) {
                    setError((err as Error).message);
                  }
                }}
              >
                导出至 Toonflow 画布
              </button>
              <button
                className="btn primary"
                onClick={async () => {
                  try {
                    const tasks = await api.renderEpisodeAll(selectedEpisodeId);
                    setNotice(
                      `已将 ${tasks.length} 个分镜依次排入 8GB 单卡串行 FIFO 队列！`,
                    );
                  } catch (e) {
                    setError((e as Error).message);
                  }
                }}
              >
                整集串行渲染
              </button>
              <button
                className="btn gold"
                onClick={async () => {
                  try {
                    const t = await api.composeEpisode(selectedEpisodeId, {
                      enable_ai_watermark: true,
                      trim_silence_frames: true,
                      enable_audio_ducking: true,
                    });
                    setNotice(
                      `已提交红果标准商业母带合成任务 (Task: ${t.id.slice(0, 8)})`,
                    );
                  } catch (e) {
                    setError((e as Error).message);
                  }
                }}
              >
                合成红果 1080P 母带
              </button>
            </div>
          </div>

          <div
            className="card"
            style={{
              marginBottom: 16,
              borderColor: 'rgba(91, 124, 250, 0.45)',
            }}
          >
            <div className="panel-header" style={{ marginBottom: 6 }}>
              <strong>
                Antigravity SDK 小说一键拆集拆镜（自动匹配剧组演员 + 红果节奏 + 无字幕纯净 Prompt）
              </strong>
              <div className="row">
                <span className="muted">目标镜数:</span>
                <input
                  type="number"
                  min={2}
                  max={20}
                  style={{ width: 64 }}
                  value={novelShotCount}
                  onChange={(e) => setNovelShotCount(Number(e.target.value))}
                />
                <button
                  className="btn"
                  disabled={breakingDown || !selectedProjectId || novelText.trim().length < 20}
                  onClick={async () => {
                    if (!selectedProjectId) return;
                    setBreakingDown(true);
                    setError('');
                    try {
                      const res = await api.extractProjectCharacters(
                        selectedProjectId,
                        novelText,
                      );
                      const [updatedActors, updatedCasts] = await Promise.all([
                        api.listActors(),
                        api.listCasts(selectedProjectId),
                      ]);
                      setActors(updatedActors);
                      setCasts(updatedCasts);
                      setNotice(
                        `已加载 ${res.loaded_skills.length} 个外部 Skill (${res.style_key})，自动新建 ${res.created_actors} 位全局演员、绑定 ${res.created_casts} 个剧内角色！`,
                      );
                    } catch (e) {
                      setError((e as Error).message);
                    } finally {
                      setBreakingDown(false);
                    }
                  }}
                >
                  1. 一键抽角色入库
                </button>
                <button
                  className="btn primary"
                  disabled={breakingDown || novelText.trim().length < 20}
                  onClick={async () => {
                    if (!selectedEpisodeId) return;
                    setBreakingDown(true);
                    setError('');
                    try {
                      const created = await api.breakdownNovel(selectedEpisodeId, {
                        novel_text: novelText,
                        target_shot_count: novelShotCount,
                        prefer_h3_engine: 'COMFYUI_MINIMAX_H3',
                      });
                      setShots((prev) => [...prev, ...created]);
                      setNovelText('');
                      setNotice(
                        `Antigravity SDK 已自动拆解并入库 ${created.length} 个分镜！`,
                      );
                    } catch (e) {
                      setError((e as Error).message);
                    } finally {
                      setBreakingDown(false);
                    }
                  }}
                >
                  {breakingDown ? 'Antigravity 正在拆镜...' : 'Antigravity 一键拆镜'}
                </button>
              </div>
            </div>
            <textarea
              value={novelText}
              onChange={(e) => setNovelText(e.target.value)}
              placeholder="直接粘贴一章小说原文（建议 300~3000 字），点击右侧【Antigravity 一键拆镜】即可自动拆出黄金前 3 秒钩子、双引擎分镜、台词与 H3 R2V 导演 Prompt..."
              style={{ minHeight: 84 }}
            />
          </div>

          <div className="form-grid" style={{ marginBottom: 16 }}>
            <div className="field">
              <label>出演角色（自动注入参考图/LoRA/TTS/3D）</label>
              <select
                value={shotCastId}
                onChange={(e) => setShotCastId(e.target.value)}
              >
                <option value="">-- 无特定角色 / 空镜 --</option>
                {casts.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.role_name}[{c.age_stage || '默认'}·{c.outfit_name || '常服'}]（{c.actor?.stage_name}）
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label>混合渲染引擎路由</label>
              <select
                value={shotEngine}
                onChange={(e) => setShotEngine(e.target.value as RenderEngine)}
              >
                <option value="BLENDER_EEVEE">
                  分支 A: Blender Eevee (1080P 直出, 常规文戏)
                </option>
                <option value="COMFYUI_WAN_I2V">
                  分支 B: Wan2.1 GGUF Q4 (480P→超分1080P, 高燃)
                </option>
                <option value="COMFYUI_MINIMAX_H3">
                  分支 B: MiniMax H3 FL2VA INT8 (480P 音画同步→超分1080P)
                </option>
                <option value="COMFYUI_LIVEPORTRAIT">
                  分支 B: LivePortrait (480P→超分1080P, 口型特写)
                </option>
              </select>
            </div>
            <div className="field">
              <label>单镜头强节奏时长 (1.5~3.5s)</label>
              <input
                type="number"
                step="0.1"
                min="1.0"
                max="6.0"
                value={shotDuration}
                onChange={(e) => setShotDuration(Number(e.target.value))}
              />
            </div>
            <div className="field">
              <label>台词字幕（自动锚定 25% 安全区）</label>
              <input
                value={shotDialogue}
                onChange={(e) => setShotDialogue(e.target.value)}
                placeholder="输入高爽感台词..."
              />
            </div>
            <div className="field">
              <label>本地打斗 VFX 后期预设（零云端费用）</label>
              <select
                value={shotVfxPreset || 'NONE'}
                onChange={(e) =>
                  setShotVfxPreset(e.target.value as Shot['vfx_preset'])
                }
              >
                <option value="NONE">无特效（文戏/常规）</option>
                <option value="IMPACT_LIGHT">轻击命中（微屏震+闪光）</option>
                <option value="IMPACT_HEAVY">重击破防（强屏震+高反差锐化）</option>
                <option value="ULTIMATE_FLASH">大招爆发（黑白冲击帧+强屏震）</option>
                <option value="SPEED_SLASH">高速斩击（极速锐化+刀光震屏）</option>
              </select>
            </div>
            <div className="field">
              <label>画面与运镜动作描述</label>
              <input
                value={shotAction}
                onChange={(e) => setShotAction(e.target.value)}
                placeholder="close-up dramatic stare, slow push-in"
              />
            </div>
            <div className="field" style={{ justifyContent: 'flex-end' }}>
              <label className="row muted" style={{ marginBottom: 4 }}>
                <input
                  type="checkbox"
                  checked={shotGolden3s}
                  onChange={(e) => setShotGolden3s(e.target.checked)}
                />
                标记为黄金前 3 秒（自动切换 AI 高燃引擎）
              </label>
              <button className="btn primary" onClick={handleCreateShot}>
                + 添加分镜
              </button>
            </div>
          </div>

          <div className="grid-3">
            {shots.map((shot) => (
              <div className="card" key={shot.id}>
                <div className="panel-header" style={{ marginBottom: 4 }}>
                  <strong>
                    镜头 #{shot.sequence_order} (v{shot.revision})
                  </strong>
                  <div className="row">
                    {shot.is_golden_3s && (
                      <span className="badge gold">黄金前3秒</span>
                    )}
                    <label className="row muted" style={{ fontSize: 11 }}>
                      <input
                        type="checkbox"
                        checked={Boolean(shot.chain_from_prev)}
                        onChange={async (e) => {
                          const updated = await api.updateShot(shot.id, {
                            chain_from_prev: e.target.checked,
                          });
                          setShots((prev) =>
                            prev.map((s) => (s.id === shot.id ? updated : s)),
                          );
                        }}
                      />
                      首尾帧衔接
                    </label>
                    <span
                      className={`badge ${
                        shot.status === 'READY' ? 'success' : 'primary'
                      }`}
                    >
                      {shot.status}
                    </span>
                  </div>
                </div>

                <div className="muted">
                  演员：
                  {shot.cast
                    ? `${shot.cast.role_name}[${shot.cast.age_stage || '默认'}·${shot.cast.outfit_name || '常服'}] (${shot.cast.actor?.stage_name})`
                    : '未指派'}{' '}
                  | 时长上限：{shot.max_duration_sec}s
                </div>
                <div style={{ fontSize: 13 }}>
                  「{shot.dialogue_text || '（无台词 / 动作镜头）'}」
                </div>

                <div className="field">
                  <label>引擎路由切换</label>
                  <select
                    value={shot.render_engine}
                    onChange={(e) =>
                      void handleEngineSwitch(
                        shot,
                        e.target.value as RenderEngine,
                      )
                    }
                  >
                    <option value="BLENDER_EEVEE">分支 A: Blender Eevee (1080P 直出)</option>
                    <option value="COMFYUI_WAN_I2V">分支 B: Wan2.1 I2V (480P→超分)</option>
                    <option value="COMFYUI_MINIMAX_H3">分支 B: MiniMax H3 INT8 (480P→超分)</option>
                    <option value="COMFYUI_LIVEPORTRAIT">分支 B: LivePortrait (口型微动)</option>
                  </select>
                </div>

                <div className="field">
                  <label>本地打斗 VFX 后期预设</label>
                  <select
                    value={shot.vfx_preset || 'NONE'}
                    onChange={async (e) => {
                      const nextPreset = e.target.value as Shot['vfx_preset'];
                      const autoSfx =
                        !shot.sfx_path && nextPreset
                          ? presetDefaultSfx[nextPreset] || ''
                          : undefined;
                      const updated = await api.updateShot(shot.id, {
                        vfx_preset: nextPreset,
                        ...(autoSfx ? { sfx_path: autoSfx } : {}),
                      });
                      setShots((prev) =>
                        prev.map((s) => (s.id === shot.id ? updated : s)),
                      );
                    }}
                  >
                    <option value="NONE">无特效</option>
                    <option value="IMPACT_LIGHT">轻击命中（微屏震+闪光）</option>
                    <option value="IMPACT_HEAVY">重击破防（强屏震+高反差）</option>
                    <option value="ULTIMATE_FLASH">大招爆发（黑白冲击帧+强屏震）</option>
                    <option value="SPEED_SLASH">高速斩击（锐化+刀光震屏）</option>
                  </select>
                </div>

                <div className="row" style={{ gap: 8, marginTop: 6 }}>
                  <div className="field" style={{ flex: 1 }}>
                    <label>3D 动作 (.bvh)</label>
                    <select
                      value={shot.bvh_motion_path || ''}
                      onChange={async (e) => {
                        const updated = await api.updateShot(shot.id, {
                          bvh_motion_path: e.target.value,
                        });
                        setShots((prev) =>
                          prev.map((s) => (s.id === shot.id ? updated : s)),
                        );
                      }}
                    >
                      <option value="">-- 默认/无动作 --</option>
                      {motionLibrary.map((m) => (
                        <option key={m.path} value={m.path}>
                          {m.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field" style={{ flex: 1 }}>
                    <label>卡点音效 (SFX)</label>
                    <select
                      value={shot.sfx_path || ''}
                      onChange={async (e) => {
                        const updated = await api.updateShot(shot.id, {
                          sfx_path: e.target.value,
                        });
                        setShots((prev) =>
                          prev.map((s) => (s.id === shot.id ? updated : s)),
                        );
                      }}
                    >
                      <option value="">-- 无/按特效自动 --</option>
                      {sfxLibrary.map((s) => (
                        <option key={s.path} value={s.path}>
                          {s.name}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="row" style={{ marginTop: 6 }}>
                  <button
                    className="btn"
                    style={{ fontSize: 12 }}
                    onClick={async () => {
                      try {
                        setError('');
                        setNotice(`正在用 Blender 渲染镜头 #${shot.sequence_order} 的 3D 剑气/冲击波首帧...`);
                        const res = await api.generateShotVfxKeyframe(shot.id);
                        setShots((prev) =>
                          prev.map((s) =>
                            s.id === shot.id
                              ? {
                                  ...s,
                                  keyframe_image_path: res.keyframe_image_path,
                                  bvh_motion_path: res.bvh_motion_path,
                                  sfx_path: res.sfx_path,
                                  vfx_preset: res.vfx_preset as Shot['vfx_preset'],
                                }
                              : s,
                          ),
                        );
                        setNotice(`镜头 #${shot.sequence_order} 3D 剑气/冲击波首帧已锁定，可直接提交 MiniMax-H3 FL2VA 图生视频！`);
                      } catch (err) {
                        setError((err as Error).message);
                      }
                    }}
                  >
                    ⚔️ 生成 3D 剑气/冲击波首帧
                  </button>
                </div>

                {shot.keyframe_image_path && (
                  <div style={{ marginTop: 6 }}>
                    <div className="muted" style={{ fontSize: 12, marginBottom: 4 }}>
                      🔒 两段式首图已锁脸（渲染视频将像素级锁定此首帧）
                    </div>
                    <img
                      src={`/media/${shot.keyframe_image_path}`}
                      alt={`镜 #${shot.sequence_order} 关键帧首图`}
                      style={{
                        width: '100%',
                        maxHeight: 200,
                        objectFit: 'contain',
                        borderRadius: 8,
                        background: '#111',
                      }}
                    />
                  </div>
                )}

                {shot.upscaled_video_path && (
                  <video
                    controls
                    src={`/media/${shot.upscaled_video_path}`}
                    style={{
                      width: '100%',
                      maxHeight: 260,
                      borderRadius: 8,
                      background: '#000',
                    }}
                  />
                )}

                <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>
                  <button
                    className="btn"
                    onClick={async () => {
                      setError('');
                      try {
                        const res = await api.generateShotKeyframe(shot.id);
                        if (res.image_path) {
                          setShots((prev) =>
                            prev.map((item) =>
                              item.id === shot.id
                                ? { ...item, keyframe_image_path: res.image_path }
                                : item,
                            ),
                          );
                        }
                        setNotice(res.message);
                      } catch (e) {
                        setError((e as Error).message);
                      }
                    }}
                  >
                    生成首图
                  </button>
                  <label className="btn" style={{ cursor: 'pointer' }}>
                    上传锁脸首图
                    <input
                      type="file"
                      accept=".png,.jpg,.jpeg,.webp"
                      style={{ display: 'none' }}
                      onChange={async (e) => {
                        const file = e.target.files?.[0];
                        if (!file) return;
                        setError('');
                        try {
                          const res = await api.uploadShotKeyframe(shot.id, file);
                          setShots((prev) =>
                            prev.map((item) =>
                              item.id === shot.id
                                ? { ...item, keyframe_image_path: res.keyframe_image_path }
                                : item,
                            ),
                          );
                          setNotice(`分镜 #${shot.sequence_order} 关键帧首图已锁定！`);
                        } catch (err) {
                          setError((err as Error).message);
                        } finally {
                          e.target.value = '';
                        }
                      }}
                    />
                  </label>
                  <button
                    className="btn"
                    onClick={async () => {
                      await api.renderShot(shot.id);
                      setNotice(`分镜 #${shot.sequence_order} 已加入串行队列`);
                    }}
                  >
                    单镜渲染
                  </button>
                  <button
                    className="btn gold"
                    onClick={() => void handleRerollShot(shot)}
                  >
                    防废片重抽 (v{shot.revision + 1})
                  </button>
                </div>
              </div>
            ))}
          </div>

          {currentEpisode?.final_video_path && (
            <div className="panel" style={{ marginTop: 18 }}>
              <h3>商业成片母带预览（1080x1920 30fps H.264 + 安全区字幕）</h3>
              <video
                controls
                src={`/media/${currentEpisode.final_video_path}`}
                style={{
                  maxHeight: 480,
                  borderRadius: 10,
                  background: '#000',
                  marginTop: 8,
                }}
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
};
