"""覆盖预览、上传、节点配置与停机流程的回归用例。"""

import asyncio
from io import BytesIO
from unittest.mock import AsyncMock

from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient
import pytest

from app import security
from app.config import settings
from app.main import app
from app.queue.gpu_queue import SingleWorkerGPUQueue


def test_media_preview_scope_and_ranges() -> None:
  """临时素材和成片支持预览，候选目录之外的文件及模型文件不可预览。"""
  client = TestClient(app)
  for rel in ("assets/audio/preview.wav", "outputs/shots/preview.mp4"):
    (settings.data_dir / rel).write_bytes(b"abcdef")
    response = client.get(f"/media/{rel}", headers={"Range": "bytes=2-3"})
    assert (response.status_code, response.content) == (206, b"cd")
    assert client.head(f"/media/{rel}").status_code == 200
  for rel in ("private.json", "temp/preview.mp4", "assets/actors/model.safetensors"):
    (settings.data_dir / rel).write_bytes(b"private")
    assert client.get(f"/media/{rel}").status_code == 404


def test_image_upload_read_limit(monkeypatch) -> None:
  """边界大小的图片可保存，超过上限时只读取到判定所需的一个额外字节。"""
  limit = 64
  monkeypatch.setattr(security, "MAX_IMAGE_UPLOAD_BYTES", limit)
  content = b"\x89PNG\r\n\x1a\n".ljust(limit, b"\x00")
  upload = UploadFile(BytesIO(content), filename="frame.png")
  path = asyncio.run(security.save_uploaded_image(upload, "keyframes"))
  assert (settings.data_dir / path).read_bytes() == content
  large_stream = BytesIO(content * 4)
  with pytest.raises(HTTPException) as error:
    asyncio.run(security.save_uploaded_image(UploadFile(large_stream, filename="frame.png"), "keyframes"))
  assert error.value.status_code == 413
  assert large_stream.tell() == limit + 1


def test_https_node_policy_after_configuration_change(monkeypatch, queue_without_renderer) -> None:
  """撤销信任后已有节点显示离线，同时还能探测和调度其他节点。"""
  from app.queue.cluster_pool import cluster_pool
  from app.renderers.comfyui_client import ComfyUIClient

  address = "https://render.example.com/comfy"
  monkeypatch.setattr(ComfyUIClient, "check_health", AsyncMock(return_value={"online": True}))
  with TestClient(app) as client:
    node = {"name": "测试隧道", "base_url": address}
    assert client.post("/api/nodes", json=node).status_code == 422
    monkeypatch.setattr(settings, "allowed_service_hosts", ["render.example.com"])
    registered = client.post("/api/nodes", json=node)
    assert registered.status_code == 201
    assert not asyncio.run(cluster_pool.pick_available_comfy_node()).is_local
    monkeypatch.setattr(settings, "allowed_service_hosts", [])
    health = client.post("/api/nodes/probe-all").json()
    assert health["online"] == 1
    assert asyncio.run(cluster_pool.pick_available_comfy_node()).is_local


def test_whitelisted_public_https_ip_policy(monkeypatch) -> None:
  """验证白名单公网 HTTPS IP 允许放行，但明文 HTTP 与云元数据 IP 仍被严格拦截。"""
  monkeypatch.setattr(settings, "allowed_service_hosts", ["127.0.0.1", "localhost", "39.106.124.12"])
  assert security.validate_service_url("https://39.106.124.12:38432/") == "https://39.106.124.12:38432"
  with pytest.raises(ValueError):
    security.validate_service_url("http://39.106.124.12:38432")
  monkeypatch.setattr(settings, "allowed_service_hosts", ["169.254.169.254"])
  with pytest.raises(ValueError):
    security.validate_service_url("https://169.254.169.254/latest/meta-data")


def test_shutdown_waits_for_dispatched_jobs() -> None:
  """关闭调度器应等到已派发任务结束，再清空活跃任务集合。"""
  async def exercise_shutdown() -> None:
    """用事件控制任务结束时间，以确定性方式检查停机顺序。"""
    queue = SingleWorkerGPUQueue()
    release = asyncio.Event()
    job = asyncio.create_task(release.wait())
    queue._active_jobs.add(job)
    stopping = asyncio.create_task(queue.stop())
    await asyncio.sleep(0)
    assert not stopping.done()
    release.set()
    await stopping
    assert job.done() and not queue._active_jobs

  asyncio.run(exercise_shutdown())


def test_remote_only_mode_skips_local_node_and_routes_image_gen(
    monkeypatch, queue_without_renderer
) -> None:
  """纯远程模式下不创建/不回退本机兜底节点，且 ImageGenService 通过 cluster_pool 调度远程节点。"""
  from app.queue.cluster_pool import cluster_pool
  from app.renderers.comfyui_client import ComfyUIClient
  from app.renderers.image_gen_service import ImageGenService

  monkeypatch.setattr(settings, "remote_only_mode", True)
  monkeypatch.setattr(
      settings,
      "allowed_service_hosts",
      ["127.0.0.1", "localhost", "39.106.124.12"],
  )
  monkeypatch.setattr(
      ComfyUIClient,
      "check_health",
      AsyncMock(return_value={"online": True, "vram_free_mb": 6000.0}),
  )

  with TestClient(app) as client:
    # 未注册远程节点时，列表应为空（不自动生成本机兜底节点）
    assert client.get("/api/nodes").json() == []
    assert asyncio.run(cluster_pool.pick_available_comfy_node()) is None

    # 注册一台远程 HTTPS ComfyUI 节点（携带 api_token）
    resp = client.post(
        "/api/nodes",
        json={
            "name": "远程测试节点PC1",
            "base_url": "https://39.106.124.12:38432",
            "api_token": "secret-test-token",
            "priority": 10,
        },
    )
    assert resp.status_code == 201

    picked = asyncio.run(cluster_pool.pick_available_comfy_node())
    assert picked is not None
    assert not picked.is_local
    assert picked.base_url == "https://39.106.124.12:38432"

    # 验证 ComfyUIClient._auth_headers() 可正常生成 Bearer 鉴权头
    probe_client = ComfyUIClient(
        base_url=picked.base_url, api_token=picked.api_token
    )
    assert probe_client._auth_headers() == {
        "Authorization": "Bearer secret-test-token"
    }

    # 验证 ImageGenService 通过 cluster_pool 选中远程节点完成文生图
    svc = ImageGenService()
    monkeypatch.setattr(
        svc, "_detect_first_checkpoint", AsyncMock(return_value="sdxl_turbo.safetensors")
    )
    monkeypatch.setattr(ComfyUIClient, "free_vram", AsyncMock(return_value=True))
    monkeypatch.setattr(
        ComfyUIClient,
        "queue_prompt_and_wait",
        AsyncMock(return_value={"outputs": {"9": {"images": [{"filename": "out.png"}]}}}),
    )

    async def fake_download(history_entry, target_path, client=None):
      assert client is not None
      assert client.base_url == "https://39.106.124.12:38432"
      assert client._auth_headers() == {
          "Authorization": "Bearer secret-test-token"
      }
      target_path.parent.mkdir(parents=True, exist_ok=True)
      target_path.write_bytes(b"fake-png-bytes")
      return target_path

    monkeypatch.setattr(svc, "_download_first_image", fake_download)
    result = asyncio.run(
        svc.generate_image(
            subject_prompt="古风青衣剑客",
            output_rel_path="assets/actors/test_remote_t2i.png",
            provider_override="comfyui",
        )
    )
    assert result["status"] == "GENERATED"
    assert result["provider"] == "comfyui"
    assert result["node_name"] == "远程测试节点PC1"
    assert (settings.data_dir / result["image_path"]).exists()
