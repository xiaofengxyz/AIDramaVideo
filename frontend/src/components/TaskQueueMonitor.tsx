/**
 * 单卡 8GB 显存串行 FIFO 队列实时监控面板（基于 SSE EventSource）。
 */

import React, { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { GPUWorkerNode, RenderTask } from '../types';

export const TaskQueueMonitor: React.FC = () => {
  const [tasks, setTasks] = useState<RenderTask[]>([]);
  const [nodes, setNodes] = useState<GPUWorkerNode[]>([]);
  const [nodeName, setNodeName] = useState('');
  const [nodeUrl, setNodeUrl] = useState('');
  const [nodeToken, setNodeToken] = useState('');
  const [nodeError, setNodeError] = useState('');
  const [sseConnected, setSseConnected] = useState(false);
  const [lastVramEvent, setLastVramEvent] = useState<string>('待命');

  const refreshTasks = async () => {
    try {
      setTasks(await api.listTasks());
    } catch {
      // 忽略瞬时网络抖动
    }
  };

  const refreshNodes = async () => {
    try {
      setNodes(await api.listNodes());
    } catch {
      // 忽略瞬时网络抖动
    }
  };

  useEffect(() => {
    void refreshTasks();
    void refreshNodes();
    const es = new EventSource('/api/tasks/stream');
    es.addEventListener('connected', () => setSseConnected(true));
    es.addEventListener('task_updated', () => {
      void refreshTasks();
    });
    es.addEventListener('cluster_health', () => {
      void refreshNodes();
    });
    es.addEventListener('vram_guard', (evt) => {
      try {
        const parsed = JSON.parse((evt as MessageEvent).data);
        setLastVramEvent(
          `${parsed.data?.reason || 'VRAM Guard'} -> freed=${String(parsed.data?.freed)}`,
        );
      } catch {
        // 忽略解析异常
      }
    });
    es.onerror = () => setSseConnected(false);
    return () => es.close();
  }, []);

  const handleAddNode = async () => {
    if (!nodeName.trim() || !nodeUrl.trim()) return;
    try {
      setNodeError('');
      await api.createNode({
        name: nodeName.trim(),
        base_url: nodeUrl.trim(),
        api_token: nodeToken.trim(),
        gpu_tier: 'RTX_5070_8G',
        priority: 10,
      });
      setNodeName('');
      setNodeUrl('');
      setNodeToken('');
      await refreshNodes();
    } catch (e) {
      setNodeError((e as Error).message);
    }
  };

  return (
    <div>
      <div className="panel">
        <div className="panel-header">
          <div className="row">
            <h2>异地 / 多卡 8GB GPU 算力节点池（离线自动回退本机 4060）</h2>
          </div>
          <button
            className="btn primary"
            onClick={async () => {
              await api.probeAllNodes();
              await refreshNodes();
            }}
          >
            立即探测全部节点在线状态
          </button>
        </div>

        {nodeError && <div className="error-banner">{nodeError}</div>}

        <div className="form-grid" style={{ marginBottom: 14 }}>
          <div className="field">
            <label>异地节点名称（如：异地 5070-A）</label>
            <input
              value={nodeName}
              onChange={(e) => setNodeName(e.target.value)}
              placeholder="异地 RTX 5070 #1"
            />
          </div>
          <div className="field">
            <label>Tailscale 内网地址或 HTTPS 隧道（严禁裸公网 HTTP）</label>
            <input
              value={nodeUrl}
              onChange={(e) => setNodeUrl(e.target.value)}
              placeholder="http://100.64.0.11:8188"
            />
          </div>
          <div className="field">
            <label>可选鉴权 Bearer Token（HTTPS 隧道推荐）</label>
            <input
              type="password"
              value={nodeToken}
              onChange={(e) => setNodeToken(e.target.value)}
              placeholder="留空表示 Tailscale 私有内网直连"
            />
          </div>
          <div className="field" style={{ justifyContent: 'flex-end' }}>
            <button className="btn primary" onClick={() => void handleAddNode()}>
              + 接入异地 5070 节点
            </button>
          </div>
        </div>

        <div className="grid-3">
          {nodes.map((node) => (
            <div className="card" key={node.id}>
              <div className="panel-header" style={{ marginBottom: 2 }}>
                <strong>{node.name}</strong>
                <span
                  className={`badge ${
                    !node.enabled
                      ? ''
                      : node.status === 'ONLINE'
                        ? 'success'
                        : 'danger'
                  }`}
                >
                  {!node.enabled ? '已禁用' : node.status}
                </span>
              </div>
              <div className="muted">
                {node.base_url} | 规格: {node.gpu_tier} | 优先级: {node.priority}
              </div>
              <div className="muted">
                空闲显存: {node.last_vram_free_mb > 0 ? `${node.last_vram_free_mb} MB` : '待探测'}
                {node.is_local ? ' (本机兜底节点)' : ' (异地弹性节点)'}
              </div>
              {node.last_error && (
                <div className="muted" style={{ color: '#fca5a5' }}>
                  最近离线原因: {node.last_error.slice(0, 80)}
                </div>
              )}
              <div className="row">
                <button
                  className="btn"
                  onClick={async () => {
                    await api.updateNode(node.id, { enabled: !node.enabled });
                    await refreshNodes();
                  }}
                >
                  {node.enabled ? '临时禁用' : '启用节点'}
                </button>
                {!node.is_local && (
                  <button
                    className="btn danger"
                    onClick={async () => {
                      await api.deleteNode(node.id);
                      await refreshNodes();
                    }}
                  >
                    移除
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <div className="row">
            <h2>单卡 8GB 显存串行 FIFO 队列监控</h2>
            <span className={`badge ${sseConnected ? 'success' : 'danger'}`}>
              {sseConnected ? 'SSE 实时连接中' : 'SSE 未连接'}
            </span>
            <span className="badge">VRAM Guard: {lastVramEvent}</span>
          </div>
          <div className="row">
            <button className="btn" onClick={() => void refreshTasks()}>
              刷新列表
            </button>
            <button
              className="btn gold"
              onClick={async () => {
                const res = await api.freeVram();
                setLastVramEvent(
                  `手动释放显存: ${res.freed ? '成功' : 'ComfyUI未启动'}`,
                );
              }}
            >
              手动释放 ComfyUI 显存 (/free)
            </button>
          </div>
        </div>

        {tasks.length === 0 ? (
          <div className="muted">当前串行队列为空，请在分镜工作台提交渲染任务。</div>
        ) : (
          <div className="grid-2">
            {tasks.map((task) => (
              <div className="card" key={task.id}>
                <div className="panel-header" style={{ marginBottom: 4 }}>
                  <strong>
                    {task.task_type} ({task.id.slice(0, 8)})
                  </strong>
                  <span
                    className={`badge ${
                      task.status === 'COMPLETED'
                        ? 'success'
                        : task.status === 'FAILED'
                          ? 'danger'
                          : 'primary'
                    }`}
                  >
                    {task.status} · {task.progress}%
                  </span>
                </div>

                <div className="progress-track">
                  <div
                    className="progress-fill"
                    style={{ width: `${task.progress}%` }}
                  />
                </div>

                <div className="muted">
                  优先级: {task.priority} | 重试次数: {task.retry_count}
                  {task.shot_id ? ` | Shot: ${task.shot_id.slice(0, 8)}` : ''}
                </div>

                {task.error_message && (
                  <div className="error-banner" style={{ marginBottom: 0 }}>
                    {task.error_message}
                  </div>
                )}

                <div className="row">
                  {task.status === 'QUEUED' && (
                    <button
                      className="btn danger"
                      onClick={async () => {
                        await api.cancelTask(task.id);
                        await refreshTasks();
                      }}
                    >
                      取消排队
                    </button>
                  )}
                  {(task.status === 'FAILED' || task.status === 'CANCELLED') && (
                    <button
                      className="btn primary"
                      onClick={async () => {
                        await api.retryTask(task.id);
                        await refreshTasks();
                      }}
                    >
                      断点重试
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
