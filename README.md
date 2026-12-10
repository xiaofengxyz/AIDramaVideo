# AI 商业短剧/漫剧本地自动化生产系统（RTX 4060 8GB 专版）

面向消费级单卡硬件（**NVIDIA RTX 4060 8GB VRAM + 32GB RAM**）打造的**全链路商业化 AI 短剧生产系统**，持续产出可直接上架**红果短剧**等平台的 `1080x1920 @ 30fps` 高清竖屏成片。

项目文档：[操作手册](USER_MANUAL.md) · [变更记录](CHANGELOG.md)

---

## 核心架构特性

1. **全局跨剧演员资产库（Global Actor Hub）**：沉淀自有可复用的数字艺人矩阵（人设、定妆照/三视图、LoRA 权重与触发词、商用 TTS 音色、`.vrm/.fbx` 3D 模型与商用版权溯源），通过 `ProjectActorCast` 实现“换装/改名不换脸”的跨剧复用。
2. **混合视频生成路由（Hybrid Renderer Router）**：
   - **分支 A（常规文戏 ~70%）**：Blender 4.5 无头模式（自动适配 `BLENDER_EEVEE_NEXT`），直出 `1080x1920 30fps` 并自动跳过 AI 超分。
   - **分支 B（黄金前 3 秒 / 高燃特写 ~30%）**：对接本地 ComfyUI API（Wan2.1 GGUF Q4 480x832 / LivePortrait），自动衔接 **Real-ESRGAN_x4plus_anime_6B 分块超分 (Tile 512) + RIFE 补帧** 至 `1080x1920 30fps`。
3. **8GB 渲染队列**：默认单节点串行，多节点可并行。任务持久化到数据库，阶段切换时调用 ComfyUI `/free`，进度通过 SSE 推送。
4. **红果短剧商业后期与合规封装**：强节奏去废帧（单镜头 1.5~3.5s）、底部向上 **25% 视觉安全区**（22%~28%）思源黑体动态字幕、Audio Ducking（`sidechaincompress`）、AI 生成合规水印开关、单镜头防废片局部重抽，严格封装为 `H.264 (yuv420p) + AAC 48kHz + faststart` MP4。
5. **版权合规软提醒与灵活模型支持**：字幕字体默认锁死免费可商用的思源黑体（SIL OFL 1.1）；模型许可协议默认采用**软提醒模式**（不拦截 `Fish Speech`、`FLUX.1-dev` 等模型入库，仅在界面标黄提示；如需强制拦截可在 `.env` 设置 `DRAMA_STRICT_LICENSE_GUARD=true`）。
6. **Toonflow-app 上游无限画布双向桥接**：已克隆并深度适配 `HBAI-Ltd/Toonflow-app`（见 `third_party/Toonflow-app`）。可在 Toonflow 中使用无限画布、`storyboardTeam` 多智能体编剧团队及 `trumanMap` 3D 预演拆解剧本，导出 `画布.json` 后在工作台一键导入，系统自动按拓扑序拆解分镜、匹配全局演员库并路由至 Blender/ComfyUI 本地 8GB 管线，也支持反向导出回 Toonflow 画布。

---

## 本地环境部署与启动指南（Windows PowerShell）

下列每段命令均从仓库根目录开始。启动脚本需要先安装前后端依赖。

### 1. 前置工具检查
确认以下本地工具已在 `PATH` 中（或通过 `backend/.env` 配置绝对路径）：
- **Python 3.10+**
- **Node.js 20+ & npm**
- **Blender 4.5 LTS**（`blender --version`）
- **FFmpeg Full Build**（`ffmpeg -version`，需包含 `libx264` 与 `libass`）
- **ComfyUI 本地服务**（默认监听 `http://127.0.0.1:8188`，并安装 `ComfyUI-GGUF`、`ComfyUI-VideoHelperSuite`、`ComfyUI-Frame-Interpolation`）

### 2. 安装并启动后端服务
```powershell
cd .\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 启动 FastAPI 服务（默认监听 http://127.0.0.1:8000，API 文档见 /docs）
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

### 3. 安装并启动前端工作台
新开一个 PowerShell 窗口：
```powershell
cd .\frontend
npm ci
npm run dev
```
打开浏览器访问：`http://localhost:5173`

### 4. 运行自动化单元测试
```powershell
cd .\backend
.\.venv\Scripts\Activate.ps1
python -m pytest tests -v
```

测试使用临时 SQLite 数据库和素材目录。工作台默认仅监听本机。需要共享预览时，在代理层配置身份验证和上传请求大小限制，限制值应兼容所需的 LoRA 和模型文件大小。

### 5. 使用远程渲染节点

Tailscale 和私网 IP 可直接注册。使用 HTTPS 隧道时，先在 `backend/.env` 中列出由你控制的完整主机名，再重启后端。例如：

```dotenv
DRAMA_ALLOWED_SERVICE_HOSTS='["localhost", "render.example.com"]'
```

将 `render.example.com` 替换为实际域名。已有节点同样使用此配置；变更后可在队列监控页重新探测。

---

## 推荐下载的商用合规本地模型清单（4060 8GB）

| 环节 | 模型文件 | 许可协议 | 放置目录（ComfyUI） |
| :--- | :--- | :--- | :--- |
| 首帧/定妆照 | `flux1-schnell-Q4_K_S.gguf` | Apache-2.0 | `models/unet/` |
| 图生视频 480P | `wan2.1-i2v-14b-480p-Q4_K_M.gguf` | Apache-2.0 | `models/unet/` |
| 文本编码器 | `umt5-xxl-encoder-Q4_K_M.gguf` | Apache-2.0 | `models/clip/` |
| 视频 VAE | `wan_2.1_vae.safetensors` | Apache-2.0 | `models/vae/` |
| 分块超分 | `RealESRGAN_x4plus_anime_6B.pth` | BSD-3-Clause | `models/upscale_models/` |
| 流畅补帧 | `rife47.pth` | MIT | `custom_nodes/ComfyUI-Frame-Interpolation/ckpts/rife/` |
| 商用配音 | `CosyVoice2-0.5B` | Apache-2.0 | 独立本地 TTS 服务 |
| 商用字幕字体 | 思源黑体 (`Source Han Sans CN`) | SIL OFL 1.1 | Windows 系统字体库 |
