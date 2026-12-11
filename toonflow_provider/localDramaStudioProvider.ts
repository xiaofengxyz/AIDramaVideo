/**
 * Toonflow-app 原生自定义本地供应商插件（严格遵循 @toonflow/providers/types.d.ts）。
 *
 * 使用方式：
 * 1. 启动本项目的 Python 8GB 单卡串行引擎（http://127.0.0.1:8000）；
 * 2. 在 Toonflow-app 设置 -> 自定义供应商（Providers）中导入/粘贴本文件；
 * 3. 在 Toonflow 无限画布的 videoGenerationNode / audioGenerationNode 中直接选择：
 *    - `local-blender-eevee-1080p`（分支 A：Blender 4.5 无头直出 1080×1920，跳过超分）
 *    - `local-wan21-480p-upscale-1080p`（分支 B：Wan2.1 480P → /free 清显存 → Real-ESRGAN+RIFE 1080P）
 *    - `local-liveportrait-upscale-1080p`（分支 B：LivePortrait 口型微动 → 1080P）
 *    - `local-tts-cosyvoice2` / `local-tts-fish-speech`（多引擎本地商用配音）
 *
 * 支持 `saveTaskData` + `resumeTask` 断线恢复，零云端费用（¥0）。
 */

async function pollLocalTask(
  fetchFn: typeof globalThis.fetch,
  baseUrl: string,
  taskId: string,
  signal?: AbortSignal,
) {
  const cleanBase = baseUrl.replace(/\/+$/, "");
  for (let i = 0; i < 600; i++) {
    if (signal?.aborted) throw new Error("用户已取消本地渲染任务");
    const resp = await fetchFn(`${cleanBase}/api/toonflow/provider/task/${taskId}`, {
      signal,
    });
    if (!resp.ok) {
      throw new Error(`查询本地任务状态失败 (HTTP ${resp.status})`);
    }
    const data = (await resp.json()) as {
      status: string;
      error?: string;
      videoUrl?: string;
    };
    if (data.status === "COMPLETED" && data.videoUrl) {
      return [
        {
          type: "url" as const,
          mediaType: "video" as const,
          url: `${cleanBase}${data.videoUrl}`,
          mimeType: "video/mp4",
        },
      ];
    }
    if (data.status === "FAILED" || data.status === "CANCELLED") {
      const err = new Error(data.error || `本地渲染失败 (${data.status})`) as Error & {
        code?: string;
      };
      err.code = "MEDIA_TASK_FAILED";
      throw err;
    }
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
  throw new Error("等待本地 8GB 单卡串行队列渲染超时");
}

export default {
  id: "localDramaStudio4060",
  label: "本地 RTX 4060 8GB 商业短剧引擎 (Blender + ComfyUI)",
  version: "1.0.0",
  readme:
    "直连本机 FastAPI 单卡串行 FIFO 队列（127.0.0.1:8000），自动执行全局演员锁脸、/free 显存保护、Blender 4.5 直出与 Real-ESRGAN+RIFE 超分补帧。",
  rules: [
    {
      type: "input",
      field: "baseUrl",
      title: "本地 8GB 短剧引擎地址",
      value: "http://127.0.0.1:8000",
      props: { placeholder: "http://127.0.0.1:8000" },
    },
  ],
  models: [
    {
      id: "local-comfyui-image-8g",
      label: "本地 ComfyUI 8GB 商用生图 (SDXL-Lightning / Flux)",
      type: "image" as const,
      imageRatios: ["9:16", "16:9", "1:1", "3:4"],
    },
    {
      id: "local-omniroute-image-gen",
      label: "OmniRoute 中转站生图 (image-gen)",
      type: "image" as const,
      imageRatios: ["9:16", "16:9", "1:1", "3:4"],
    },
    {
      id: "local-blender-eevee-1080p",
      label: "分支 A: Blender 4.5 Eevee (1080×1920 直出)",
      type: "video" as const,
      mode: ["text", "singleImage"],
      durationResolutionMap: [
        { duration: [2, 3, 4], resolution: ["1080p"], ratio: ["9:16"] },
      ],
    },
    {
      id: "local-wan21-480p-upscale-1080p",
      label: "分支 B: Wan2.1 GGUF Q4 (480P → 超分 1080P)",
      type: "video" as const,
      mode: ["singleImage", "text"],
      durationResolutionMap: [
        { duration: [2, 3, 4], resolution: ["1080p"], ratio: ["9:16"] },
      ],
    },
    {
      id: "local-minimax-h3-480p-upscale-1080p",
      label: "分支 B: MiniMax H3 FL2VA INT8 (480P 音画同步 → 超分 1080P)",
      type: "video" as const,
      mode: ["singleImage", "text"],
      durationResolutionMap: [
        { duration: [2, 3, 4], resolution: ["1080p"], ratio: ["9:16"] },
      ],
    },
    {
      id: "local-liveportrait-upscale-1080p",
      label: "分支 B: LivePortrait 口型微动 (→ 超分 1080P)",
      type: "video" as const,
      mode: ["singleImage"],
      durationResolutionMap: [
        { duration: [2, 3, 4], resolution: ["1080p"], ratio: ["9:16"] },
      ],
    },
    {
      id: "local-tts-cosyvoice2",
      label: "本地商用 TTS: CosyVoice2-0.5B (Apache-2.0)",
      type: "audio" as const,
    },
    {
      id: "local-tts-fish-speech",
      label: "本地 TTS: Fish Speech (支持零样本克隆)",
      type: "audio" as const,
    },
  ],

  async getPrice() {
    return {
      price: "¥0 (本地显卡算力)",
      tips: "单卡 8GB 串行队列防爆保护 + 自动 /free 释放显存",
      totalAmount: 0,
    };
  },

  async generateImage(
    this: {
      config: { baseUrl?: string };
      signal?: AbortSignal;
      tool: { fetch: typeof globalThis.fetch };
    },
    request: { model: string; prompt: string },
  ) {
    const baseUrl = (this.config.baseUrl || "http://127.0.0.1:8000").replace(/\/+$/, "");
    const resp = await this.tool.fetch(
      `${baseUrl}/api/toonflow/provider/generate-image`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: request.model, prompt: request.prompt }),
        signal: this.signal,
      },
    );
    if (!resp.ok) {
      throw new Error(`本地/OmniRoute 生图失败: ${await resp.text()}`);
    }
    const payload = (await resp.json()) as { imageUrl: string; mimeType: string };
    return [
      {
        type: "url" as const,
        mediaType: "image" as const,
        url: `${baseUrl}${payload.imageUrl}`,
        mimeType: payload.mimeType || "image/png",
      },
    ];
  },

  async generateVideo(
    this: {
      config: { baseUrl?: string };
      signal?: AbortSignal;
      saveTaskData?: (data: Record<string, string>) => Promise<void>;
      tool: { fetch: typeof globalThis.fetch };
    },
    request: { model: string; prompt: string; duration?: number },
  ) {
    const baseUrl = (this.config.baseUrl || "http://127.0.0.1:8000").replace(/\/+$/, "");
    const resp = await this.tool.fetch(
      `${baseUrl}/api/toonflow/provider/generate-video`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          model: request.model,
          prompt: request.prompt,
          duration: request.duration || 2.5,
        }),
        signal: this.signal,
      },
    );
    if (!resp.ok) {
      throw new Error(`提交本地视频任务失败: ${await resp.text()}`);
    }
    const { taskId } = (await resp.json()) as { taskId: string };
    await this.saveTaskData?.({ taskId, baseUrl });
    return pollLocalTask(this.tool.fetch, baseUrl, taskId, this.signal);
  },

  async resumeTask(
    this: {
      config: { baseUrl?: string };
      signal?: AbortSignal;
      tool: { fetch: typeof globalThis.fetch };
    },
    data: { taskId?: string; baseUrl?: string },
  ) {
    if (!data.taskId) throw new Error("缺少可恢复的本地 taskId");
    const baseUrl = data.baseUrl || this.config.baseUrl || "http://127.0.0.1:8000";
    return pollLocalTask(this.tool.fetch, baseUrl, data.taskId, this.signal);
  },

  async generateAudio(
    this: {
      config: { baseUrl?: string };
      signal?: AbortSignal;
      tool: { fetch: typeof globalThis.fetch };
    },
    request: { model: string; text?: string; prompt?: string; voice?: string },
  ) {
    const baseUrl = (this.config.baseUrl || "http://127.0.0.1:8000").replace(/\/+$/, "");
    const resp = await this.tool.fetch(
      `${baseUrl}/api/toonflow/provider/generate-audio`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(request),
        signal: this.signal,
      },
    );
    if (!resp.ok) {
      throw new Error(`本地 TTS 合成失败: ${await resp.text()}`);
    }
    const payload = (await resp.json()) as { audioUrl: string; mimeType: string };
    return [
      {
        type: "url" as const,
        mediaType: "audio" as const,
        url: `${baseUrl}${payload.audioUrl}`,
        mimeType: payload.mimeType || "audio/wav",
      },
    ];
  },
};
