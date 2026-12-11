/**
 * 全局演员经纪库（Global Actor Hub）管理界面。
 * 支持创建、编辑、删除、资产文件上传（定妆照/三视图/LoRA/3D模型）及资产包 JSON 导入导出。
 */

import React, { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { ActorAsset, TtsProvider } from '../types';

const INITIAL_FORM = {
  stage_name: '',
  gender: 'female',
  age_range: '20-25',
  base_prompt: '1girl, exquisite east asian face, cinematic lighting, anime realism',
  negative_prompt: 'deformed hands, extra fingers, low quality, blurry, watermark',
  lora_path: '',
  lora_trigger_word: '',
  lora_weight: 0.8,
  tts_provider: 'cosyvoice2' as TtsProvider,
  tts_voice_id: '',
  model_3d_path: '',
  model_3d_format: 'vrm' as 'vrm' | 'fbx',
  license_type: 'COMMERCIAL_OWNED',
  commercial_license_note: '自有数字艺人资产，全链路商业分发合规',
};

export const ActorHub: React.FC = () => {
  const [actors, setActors] = useState<ActorAsset[]>([]);
  const [keyword, setKeyword] = useState('');
  const [form, setForm] = useState(INITIAL_FORM);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const importInputRef = useRef<HTMLInputElement>(null);

  const loadActors = async (kw = keyword) => {
    try {
      setError('');
      setActors(await api.listActors(kw));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  useEffect(() => {
    void loadActors('');
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.stage_name.trim()) return;
    setBusy(true);
    setError('');
    try {
      if (editingId) {
        await api.updateActor(editingId, form);
      } else {
        await api.createActor(form);
      }
      setForm(INITIAL_FORM);
      setEditingId(null);
      await loadActors();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleEdit = (actor: ActorAsset) => {
    setEditingId(actor.id);
    setForm({
      stage_name: actor.stage_name,
      gender: actor.gender,
      age_range: actor.age_range,
      base_prompt: actor.base_prompt,
      negative_prompt: actor.negative_prompt,
      lora_path: actor.lora_path,
      lora_trigger_word: actor.lora_trigger_word,
      lora_weight: actor.lora_weight,
      tts_provider: actor.tts_provider,
      tts_voice_id: actor.tts_voice_id,
      model_3d_path: actor.model_3d_path,
      model_3d_format: actor.model_3d_format,
      license_type: actor.license_type,
      commercial_license_note: actor.commercial_license_note,
    });
  };

  const handleUpload = async (actorId: string, slot: string, file?: File) => {
    if (!file) return;
    try {
      setError('');
      await api.uploadActorFile(actorId, slot, file);
      await loadActors();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const handleExport = async () => {
    try {
      const bundle = await api.exportActorBundle();
      const blob = new Blob([JSON.stringify(bundle, null, 2)], {
        type: 'application/json',
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `actor_hub_bundle_${Date.now()}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const handleImportFile = async (file?: File) => {
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const res = await api.importActorBundle(parsed, false);
      alert(`导入完成：新增 ${res.created} 名，跳过同名 ${res.skipped} 名。`);
      await loadActors();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <div>
      {error && <div className="error-banner">{error}</div>}

      <div className="panel">
        <div className="panel-header">
          <h2>{editingId ? '编辑数字艺人资产' : '签约新数字艺人（全局跨剧复用）'}</h2>
          <div className="row">
            <button className="btn" onClick={handleExport}>
              导出资产包 JSON
            </button>
            <button
              className="btn"
              onClick={() => importInputRef.current?.click()}
            >
              导入资产包 JSON
            </button>
            <input
              ref={importInputRef}
              type="file"
              accept=".json"
              style={{ display: 'none' }}
              onChange={(e) => void handleImportFile(e.target.files?.[0])}
            />
          </div>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="form-grid">
            <div className="field">
              <label>艺名（全局唯一）*</label>
              <input
                value={form.stage_name}
                onChange={(e) =>
                  setForm({ ...form, stage_name: e.target.value })
                }
                placeholder="例如：林溪"
                required
              />
            </div>
            <div className="field">
              <label>性别 / 年龄段</label>
              <div className="row">
                <select
                  value={form.gender}
                  onChange={(e) => setForm({ ...form, gender: e.target.value })}
                >
                  <option value="female">女</option>
                  <option value="male">男</option>
                  <option value="unknown">其他</option>
                </select>
                <input
                  style={{ flex: 1 }}
                  value={form.age_range}
                  onChange={(e) =>
                    setForm({ ...form, age_range: e.target.value })
                  }
                  placeholder="20-25"
                />
              </div>
            </div>
            <div className="field">
              <label>TTS 语音引擎</label>
              <select
                value={form.tts_provider}
                onChange={(e) =>
                  setForm({
                    ...form,
                    tts_provider: e.target.value as TtsProvider,
                  })
                }
              >
                <option value="cosyvoice2">CosyVoice2-0.5B (Apache-2.0 全栈商用)</option>
                <option value="fish_speech">Fish Speech (支持零样本克隆，注意权重协议)</option>
                <option value="kokoro">Kokoro-82M (Apache-2.0)</option>
                <option value="custom_commercial">自有商用音色库</option>
              </select>
            </div>
            <div className="field">
              <label>专属 TTS 音色 ID</label>
              <input
                value={form.tts_voice_id}
                onChange={(e) =>
                  setForm({ ...form, tts_voice_id: e.target.value })
                }
                placeholder="cosy_linxi_sweet_v1"
              />
            </div>
            <div className="field">
              <label>LoRA 触发词 & 强度</label>
              <div className="row">
                <input
                  style={{ flex: 1 }}
                  value={form.lora_trigger_word}
                  onChange={(e) =>
                    setForm({ ...form, lora_trigger_word: e.target.value })
                  }
                  placeholder="linxi_face"
                />
                <input
                  type="number"
                  step="0.05"
                  min="0"
                  max="2"
                  style={{ width: 80 }}
                  value={form.lora_weight}
                  onChange={(e) =>
                    setForm({ ...form, lora_weight: Number(e.target.value) })
                  }
                />
              </div>
            </div>
            <div className="field">
              <label>3D 绑定模型格式（Blender 调用）</label>
              <select
                value={form.model_3d_format}
                onChange={(e) =>
                  setForm({
                    ...form,
                    model_3d_format: e.target.value as 'vrm' | 'fbx',
                  })
                }
              >
                <option value="vrm">.vrm (二次元漫剧首选)</option>
                <option value="fbx">.fbx (通用写实/三渲二)</option>
              </select>
            </div>
            <div className="field">
              <label>许可协议（软提醒模式，不拦截入库）</label>
              <select
                value={form.license_type}
                onChange={(e) =>
                  setForm({ ...form, license_type: e.target.value })
                }
              >
                <option value="COMMERCIAL_OWNED">自有版权 (COMMERCIAL_OWNED)</option>
                <option value="APACHE-2.0">Apache-2.0</option>
                <option value="MIT">MIT</option>
                <option value="CC0">CC0 公有领域</option>
                <option value="CC-BY-NC-SA-4.0">CC-BY-NC-SA-4.0 (仅标黄提示，不拦截)</option>
                <option value="NON-COMMERCIAL">Non-Commercial (如 FLUX.1-dev，不拦截)</option>
              </select>
            </div>
            <div className="field">
              <label>商用授权溯源备注</label>
              <input
                value={form.commercial_license_note}
                onChange={(e) =>
                  setForm({ ...form, commercial_license_note: e.target.value })
                }
              />
            </div>
          </div>

          <div className="grid-2" style={{ marginTop: 12 }}>
            <div className="field">
              <label>基础人设提示词（Base Prompt）</label>
              <textarea
                value={form.base_prompt}
                onChange={(e) =>
                  setForm({ ...form, base_prompt: e.target.value })
                }
              />
            </div>
            <div className="field">
              <label>负向提示词（Negative Prompt）</label>
              <textarea
                value={form.negative_prompt}
                onChange={(e) =>
                  setForm({ ...form, negative_prompt: e.target.value })
                }
              />
            </div>
          </div>

          <div className="row" style={{ marginTop: 14 }}>
            <button className="btn primary" type="submit" disabled={busy}>
              {editingId ? '保存修改' : '入库签约演员'}
            </button>
            {editingId && (
              <button
                className="btn"
                type="button"
                onClick={() => {
                  setEditingId(null);
                  setForm(INITIAL_FORM);
                }}
              >
                取消编辑
              </button>
            )}
          </div>
        </form>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h2>全局数字艺人矩阵（共 {actors.length} 位）</h2>
          <div className="row">
            <input
              placeholder="搜索艺名或人设..."
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
            />
            <button className="btn" onClick={() => void loadActors(keyword)}>
              检索
            </button>
          </div>
        </div>

        <div className="grid-3">
          {actors.map((actor) => (
            <div className="card" key={actor.id}>
              <div className="panel-header" style={{ marginBottom: 4 }}>
                <strong>{actor.stage_name}</strong>
                <span
                  className={`badge ${actor.license_warning ? 'gold' : 'success'}`}
                  title={actor.license_warning || '商用合规'}
                >
                  {actor.license_type}
                </span>
              </div>
              {actor.license_warning && (
                <div className="muted" style={{ color: '#fcd34d' }}>
                  ⚠ {actor.license_warning}
                </div>
              )}
              <div className="row">
                <span className="badge primary">
                  TTS: {actor.tts_provider}
                  {actor.tts_voice_id ? `/${actor.tts_voice_id}` : ''}
                </span>
                <span className="badge">3D: .{actor.model_3d_format}</span>
                {actor.lora_trigger_word && (
                  <span className="badge gold">LoRA: {actor.lora_trigger_word}</span>
                )}
              </div>
              <div className="muted" style={{ minHeight: 36 }}>
                {actor.base_prompt || '暂未填写基础人设提示词'}
              </div>

              <div className="row">
                <label className="btn" style={{ fontSize: 11, padding: '4px 8px' }}>
                  上传定妆照
                  <input
                    type="file"
                    accept=".png,.jpg,.jpeg,.webp"
                    style={{ display: 'none' }}
                    onChange={(e) =>
                      void handleUpload(actor.id, 'portrait', e.target.files?.[0])
                    }
                  />
                </label>
                <label className="btn" style={{ fontSize: 11, padding: '4px 8px' }}>
                  上传 3D 模型
                  <input
                    type="file"
                    accept=".vrm,.fbx"
                    style={{ display: 'none' }}
                    onChange={(e) =>
                      void handleUpload(actor.id, 'model_3d', e.target.files?.[0])
                    }
                  />
                </label>
                <label className="btn" style={{ fontSize: 11, padding: '4px 8px' }}>
                  上传 LoRA
                  <input
                    type="file"
                    accept=".safetensors"
                    style={{ display: 'none' }}
                    onChange={(e) =>
                      void handleUpload(actor.id, 'lora', e.target.files?.[0])
                    }
                  />
                </label>
              </div>

              <div className="muted">
                定妆照: {actor.portrait_path ? '已绑定' : '未上传'} | 3D模型:{' '}
                {actor.model_3d_path ? '已绑定' : '未上传'}
              </div>

              <div className="row" style={{ marginTop: 4 }}>
                <button className="btn" onClick={() => handleEdit(actor)}>
                  编辑
                </button>
                <button
                  className="btn danger"
                  onClick={async () => {
                    if (!confirm(`确认删除全局演员「${actor.stage_name}」？`)) return;
                    try {
                      await api.deleteActor(actor.id);
                      await loadActors();
                    } catch (err) {
                      setError((err as Error).message);
                    }
                  }}
                >
                  删除
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
