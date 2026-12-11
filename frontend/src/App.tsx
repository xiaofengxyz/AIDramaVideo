import React, { useState } from 'react';
import { ActorHub } from './components/ActorHub';
import { StoryboardWorkbench } from './components/StoryboardWorkbench';
import { TaskQueueMonitor } from './components/TaskQueueMonitor';

type TabKey = 'actors' | 'storyboard' | 'queue';

export const App: React.FC = () => {
  const [tab, setTab] = useState<TabKey>('actors');

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <h1>AI 商业短剧生产系统</h1>
          <span className="badge primary">RTX 4060 8GB 单卡防爆</span>
          <span className="badge success">红果 1080×1920 30fps 合规</span>
        </div>

        <nav className="tabs">
          <button
            className={`tab-btn ${tab === 'actors' ? 'active' : ''}`}
            onClick={() => setTab('actors')}
          >
            演员经纪库 (Actor Hub)
          </button>
          <button
            className={`tab-btn ${tab === 'storyboard' ? 'active' : ''}`}
            onClick={() => setTab('storyboard')}
          >
            分镜混合路由工作台
          </button>
          <button
            className={`tab-btn ${tab === 'queue' ? 'active' : ''}`}
            onClick={() => setTab('queue')}
          >
            显存串行队列监控
          </button>
        </nav>
      </header>

      <main className="main-content">
        {tab === 'actors' && <ActorHub />}
        {tab === 'storyboard' && <StoryboardWorkbench />}
        {tab === 'queue' && <TaskQueueMonitor />}
      </main>
    </div>
  );
};
