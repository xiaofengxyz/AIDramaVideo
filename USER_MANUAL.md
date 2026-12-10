# 从一本小说到红果商业短剧：全链路实战操作手册

本手册说明**当前系统哪些能力已开箱即用**、**`Toonflow-app` 是如何嵌入协作的**，以及**从一本小说到产出 1080×1920 30fps 商业短剧剧集的完整 6 步实操流程**。

---

## 一、现状盘点：现在能直接用吗？

**可以直接启动使用！** 具体就绪度分为两层：

| 能力模块 | 当前状态 | 说明 |
| :--- | :--- | :--- |
| **前端导演工作台 + 后端串行队列** | ✅ 开箱即用 | 执行 `.\start_studio.ps1` 即可打开 `http://localhost:5173`。 |
| **全局跨剧演员库 + 换装改名覆写** | ✅ 开箱即用 | 已内置演示艺人（林溪/陆沉），支持上传定妆照、LoRA、`.vrm`/`.fbx`。 |
| **分支 A：Blender 4.5 无头渲染** | ✅ 真机已跑通 | 本机已安装 Blender 4.5.17 LTS，1080×1920 直出并跳过超分。 |
| **红果商业母带合成（FFmpeg）** | ✅ 真机已跑通 | 去废帧、25% 安全区思源黑体字幕、Audio Ducking、AI 合规水印、H.264/AAC 48kHz。 |
| **Toonflow 无限画布双向桥接** | ✅ 已对接 | 支持一键导入 Toonflow `画布.json` 并自动匹配演员与渲染路由。 |
| **分支 B：ComfyUI 480P 生视频 + 超分** | ⚙️ 需启动本地 ComfyUI | 后端调用代码与 3 套 JSON 工作流已写好，需本机启动 ComfyUI (`127.0.0.1:8188`) 并放好模型。 |
| **上游小说自动拆剧本（Toonflow）** | ⚙️ 需配置 LLM Key | 源码已克隆在 `third_party/Toonflow-app`，启动后填入 DeepSeek/Qwen/OpenAI Key 即可拆小说。 |

---

## 二、Toonflow 是如何嵌入到本项目中的？

本项目采用**“上游创作与下游 8GB 单卡渲染解耦桥接”**架构，而非把 2900 个文件的 Bun/Vue3 仓库和 Python 渲染服务硬揉成单进程：

```mermaid
flowchart LR
    Novel["小说原文 (.txt / 章节)"] --> Toonflow["上游: Toonflow-app (third_party/Toonflow-app)"]
    Toonflow -->|"1. storyboardTeam 多智能体拆剧本\n2. 无限画布排分镜\n3. trumanMap 3D 预演"| CanvasJSON["导出标准 toonflowCanvas JSON"]
    CanvasJSON -->|"一键点击【导入 Toonflow 画布 JSON】"| Bridge["本系统桥接层 (/api/toonflow/import-canvas)"]
    Bridge -->|"自动拓扑排序 + 匹配全局演员库 + 自动分配双引擎"| Engine["本系统 4060 8GB 商业量产引擎"]
    Engine -->|"分支A Blender 1080P\n分支B ComfyUI 480P→超分1080P\nFFmpeg 安全区字幕/混音/水印"| Master["红果短剧 1080x1920 30fps 成片"]
```

- **源码位置**：`d:\workplace\AIDdramaVideo\third_party\Toonflow-app`
- **桥接代码**：[toonflow_bridge.py](file:///d:/workplace/AIDdramaVideo/backend/app/integrations/toonflow_bridge.py)
- **为什么这样嵌入？**
  1. `Toonflow-app` 使用 **Bun + Vue 3**，原生强项是可视化无限画布、多智能体剧本拆解和 3D 白模预演；
  2. 本系统使用 **Python + FastAPI + SQLite WAL**，原生强项是操控 Blender 4.5、ComfyUI `/free` 显存守护、8GB 单卡串行队列和 FFmpeg 商业封装；
  3. 通过标准 `toonflowCanvas` JSON 双向桥接，两边升级互不冲突，且可以随时把本系统改好的分镜再导出回 Toonflow 无限画布里继续调。

---

## 三、从一本小说到短剧剧集：完整 6 步实操流程

### 第 1 步：启动本系统导演工作台
打开 Windows PowerShell：
```powershell
cd d:\workplace\AIDdramaVideo
.\start_studio.ps1
```
等待两个窗口启动完成，浏览器打开 **`http://localhost:5173`**。
> 首次运行已自动初始化演示数据：演员「林溪」「陆沉」、短剧《豪门逆袭：三年之期》及样例画布 `backend/data/demo_toonflow_canvas.json`。

---

### 第 2 步：在【演员经纪库 (Actor Hub)】沉淀你的数字艺人
点击顶部菜单 **「演员经纪库 (Actor Hub)」**：
1. 填写艺名（如 `林溪`）、人设提示词（Base Prompt）、LoRA 触发词、TTS 音色（`CosyVoice2` 或 `Fish Speech`）与 3D 模型格式（`.vrm` / `.fbx`）。
2. 在艺人卡片上点击 **「上传定妆照」**、**「上传 3D 模型」**、**「上传 LoRA」** 绑定本地文件。
3. **跨剧复用秘诀**：所有艺人全局沉淀，拍新剧时只需换角色名和换装提示词，彻底杜绝“换一集换一张脸”。

---

### 第 3 步：用 Toonflow 将小说拆解为分镜画布（上游创作）
你有两种方式使用 Toonflow 上游能力：

- **方式 A（最省事：下载 Toonflow 官方桌面端或运行本地源码）**：
  - 可直接安装 Toonflow Release 客户端，或在 `third_party/Toonflow-app` 下用 Bun 启动（需先安装 Bun：`powershell -c "irm bun.sh/install.ps1 | iex"`，然后 `cd third_party\Toonflow-app; bun install; bun run dev`）。
  - 在 Toonflow 中新建工作区，配置你的 LLM API Key（如 DeepSeek / 通义千问）。
  - 粘贴一章小说原文（约 1500~2500 字），调用内置的 **`storyboardTeam`（编剧 + 导演 + 审片团队）** 自动拆出：
    - 分集大纲（每集 60~90 秒，约 20~35 个镜头，前 3 秒强冲突钩子）；
    - 每个镜头的画面描述、景别、台词与建议时长；
    - 在无限画布中连线排好镜头顺序，保存工作区下的 `画布1.json`。
- **方式 B（马上体验，无需先装 Bun）**：
  - 直接使用我们已生成的标准样例文件：`d:\workplace\AIDdramaVideo\backend\data\demo_toonflow_canvas.json`，先跑通全流程！

---

### 第 4 步：建剧、选角换装、一键导入 Toonflow 画布
切到顶部菜单 **「分镜混合路由工作台」**：
1. **新建短剧项目**：输入剧名，勾选 **「AI 合规水印」**（红果平台要求），点击「新建短剧」。
2. **剧组选角与换装覆写**：
   - 从全局演员库选择「林溪」；
   - 填写本剧角色名（如 `苏婉`）与服装提示词（如 `red velvet evening gown, updo hair`）；
   - 点击「绑定进剧组」。
3. **导入 Toonflow 画布**：
   - 点击工具栏的 **「导入 Toonflow 画布 JSON」**，选择 Toonflow 生成的 `画布1.json`（或先选 `backend/data/demo_toonflow_canvas.json` 体验）。
   - 系统会自动完成 3 件事：
     - 按连线拓扑顺序生成所有分镜卡片；
     - 扫描台词/描述中出现的「苏婉」或「林溪」，自动绑定对应演员的参考图/LoRA/3D 模型/音色；
     - 自动路由引擎：**黄金前 3 秒 & 高燃镜头 → 分支 B（Wan2.1 480P→超分 1080P）**，**常规对话/3D 预演镜头 → 分支 A（Blender Eevee 1080P 直出）**。

---

### 第 5 步：8GB 单卡串行渲染 + 防废片单镜头重抽
1. **整集排队渲染**：点击 **「整集串行渲染」**，系统将整集所有镜头按序压入 **单通道 FIFO 队列（Concurrency=1）**。
   - 切到 **「显存串行队列监控」** 页签，可实时看到 SSE 进度条与每次切换阶段时的 `VRAM Guard (/free)` 显存清理日志，确保 4060 8GB 绝不 OOM 爆显存。
   - *注：如果本地暂未启动 ComfyUI，可先将分镜引擎下拉框切换为「分支 A: Blender Eevee」，立刻就能跑出真实 1080×1920 视频！*
2. **审片与防废片拦截**：
   - 渲染完成后，在每个分镜卡片上直接播放竖屏预览；
   - 如果发现某一个镜头出现崩坏（多手指、闪烁、构图歪），直接点击该卡片的 **「防废片重抽 (v2)」**，系统会以最高优先级插队单独重跑这一镜并局部替换，无需重跑整集！

---

### 第 6 步：一键合成红果标准商业母带
确认所有分镜都已 `READY` 且无废片后：
1. 点击 **「合成红果 1080P 母带」**；
2. 后台 FFmpeg 自动执行：
   - 裁除首尾冗余废帧，强制锁死单镜头强节奏时长（1.5~3.5s）；
   - 生成并烧录底部向上 **25% 视觉安全区** 思源黑体动态字幕（避开红果 App 底部文案与右侧点赞按钮）；
   - 对齐配音并自动对 BGM 执行 **Audio Ducking（人声出现自动压低背景音乐）**；
   - 角落叠加“内容由 AI 辅助生成”合规水印；
   - 封装为 `1080x1920, 30fps, H.264 (yuv420p), AAC 48kHz, +faststart` 高码率 MP4。
3. 合成完成后，直接在工作台底部预览成片，成片原文件位于：`backend/data/outputs/episodes/<project_id>/`。

---

## 四、后续进阶联调建议
如果你准备正式进入**每日量产模式**，还可以继续让我帮你补齐以下 2 个自动化环节：
1. **内置轻量级“小说一键拆集拆镜”面板**：不想切去 Toonflow 桌面端时，直接在本工作台贴入小说文本 + 填入 DeepSeek/通义千问 API Key，一键生成分镜并落库。
2. **批量自动 TTS 配音节点**：渲染前自动把每镜 `dialogue_text` 发送给你本地的 **CosyVoice2** 或 **Fish Speech** 服务，自动生成 `.wav` 并回填到分镜的 `audio_tts_path` 中，实现 100% 无人值守出片。
