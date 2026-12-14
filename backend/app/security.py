"""安全防护与商用版权合规守卫模块。

实现审计报告中的核心安全防线：
1. SafePathResolver: 严防路径穿越 (Path Traversal) 读写沙箱外文件。
2. UploadValidator: 上传文件扩展名白名单与安全文件名生成。
3. ServiceURLGuard: 防止 ComfyUI/TTS 服务端点 SSRF 攻击。
4. CommercialLicenseGuard: 拦截 CC BY-NC 等非商业许可协议资产。
"""

from ipaddress import ip_address, ip_network
from pathlib import Path
import re
from urllib.parse import urlsplit
import uuid

from fastapi import HTTPException, UploadFile, status

from app.config import settings

# Tailscale / CGNAT 加密虚拟局域网段 (100.64.0.0/10)
TAILSCALE_CGNAT_NET = ip_network("100.64.0.0/10")
# 本机和远程渲染节点支持的私网地址段。
SERVICE_NETWORKS = tuple(ip_network(network) for network in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
)) + (TAILSCALE_CGNAT_NET,)

# 允许上传的资产文件扩展名白名单
ALLOWED_ASSET_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".vrm",
    ".fbx",
    ".glb",
    ".gltf",
    ".bvh",
    ".safetensors",
    ".wav",
    ".mp3",
    ".flac",
    ".mp4",
    ".blend",
}

# 允许商用变现的许可协议白名单
COMMERCIAL_ALLOWED_LICENSES = {
    "COMMERCIAL_OWNED",
    "MIT",
    "APACHE-2.0",
    "BSD-3-CLAUSE",
    "CC0",
    "SIL-OFL-1.1",
    "OPEN-RAIL++-M",
}

# 明确禁止的非商用协议关键词
FORBIDDEN_LICENSE_PATTERNS = (
    "NC",
    "NON-COMMERCIAL",
    "NONCOMMERCIAL",
    "CC-BY-NC",
)


def resolve_safe_path(
    relative_or_abs_path: str,
    allowed_roots: tuple[Path, ...] | None = None,
) -> Path:
  """校验并解析路径，防止路径穿越攻击。

  Args:
    relative_or_abs_path: 待校验的文件路径字符串。
    allowed_roots: 允许访问的根目录元组，默认限定在 data_dir 与 workflow_dir 内。

  Returns:
    解析后的安全绝对 Path 对象。

  Raises:
    HTTPException: 当路径试图逃逸出允许的沙箱目录时抛出 403 异常。
  """
  roots = allowed_roots or (
      settings.data_dir.resolve(),
      settings.workflow_dir.resolve(),
  )
  raw_path = Path(relative_or_abs_path)
  if not raw_path.is_absolute():
    candidate = (settings.data_dir / raw_path).resolve()
  else:
    candidate = raw_path.resolve()

  for root in roots:
    try:
      candidate.relative_to(root.resolve())
      return candidate
    except ValueError:
      continue

  raise HTTPException(
      status_code=status.HTTP_403_FORBIDDEN,
      detail=f"路径安全校验失败：禁止访问沙箱目录外的路径 ({relative_or_abs_path})",
  )


def sanitize_upload_filename(original_filename: str) -> str:
  """校验上传文件扩展名并生成防碰撞的 UUID 安全文件名。

  Args:
    original_filename: 客户端提交的原始文件名。

  Returns:
    安全的新文件名（格式: `<uuid><ext>`）。

  Raises:
    HTTPException: 扩展名不在白名单时抛出 400 异常。
  """
  ext = Path(original_filename or "").suffix.lower()
  if ext not in ALLOWED_ASSET_EXTENSIONS:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"不支持的资产文件格式: '{ext}'，仅允许 {sorted(ALLOWED_ASSET_EXTENSIONS)}",
    )
  return f"{uuid.uuid4().hex}{ext}"


def validate_service_url(url: str) -> str:
  """校验本地或异地 ComfyUI/TTS 节点 URL，防范云元数据 SSRF 攻击。

  允许范围：
  1. 本机回环 (`127.0.0.1` / `localhost`)；
  2. Tailscale 加密虚拟局域网 (`100.64.0.0/10`)；
  3. 私有局域网 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`)；
  4. 管理员在 allowed_service_hosts 中明确列出的 HTTPS 隧道域名。
  严禁访问 `169.254.0.0/16` 等云元数据地址与明文 HTTP 公网地址。
  """
  value = (url or "").strip().rstrip("/")
  if "\\" in value or any(ord(char) < 32 or ord(char) == 127 for char in value):
    raise ValueError("服务 URL 含有非法字符")
  parsed = urlsplit(value)
  if parsed.scheme not in ("http", "https"):
    raise ValueError(f"非法服务协议: {parsed.scheme}")
  host = (parsed.hostname or "").strip()
  if not host:
    raise ValueError("服务 URL 缺少主机名")

  if parsed.username is not None or parsed.query or parsed.fragment or "%" in parsed.netloc:
    raise ValueError("服务基址不能包含凭据、查询参数、片段或编码主机名")
  if parsed.port == 0:  # 读取 port 同时校验端口的格式和范围。
    raise ValueError("服务 URL 的端口不能为 0")
  trusted_hosts = {name.strip().lower() for name in settings.allowed_service_hosts}
  try:
    ip_obj = ip_address(host)
  except ValueError:
    # 域名以运维配置为信任边界，仅允许精确匹配，避免接受任意 HTTPS 目标。
    if host.lower() in trusted_hosts and (parsed.scheme == "https" or host.lower() == "localhost"):
      return value
    raise ValueError("请使用已配置 DRAMA_ALLOWED_SERVICE_HOSTS 的 HTTPS 域名或内网 IP")
  # 严格拦截链路本地（含云元数据 169.254.169.254）及未指定地址，防止 SSRF 攻击。
  if ip_obj.is_link_local or ip_obj.is_unspecified:
    raise ValueError("禁止访问链路本地或云元数据保留 IP 地址")
  if ip_obj.is_loopback or any(ip_obj in network for network in SERVICE_NETWORKS):
    return value
  # 公网 IP 仅允许通过管理员白名单且强制使用 HTTPS 加密协议访问。
  if host.lower() in trusted_hosts and parsed.scheme == "https":
    return value
  raise ValueError("服务 IP 必须属于回环、私网、Tailscale 网段，或已配置白名单的 HTTPS 公网 IP")


def get_license_risk_warning(license_type: str) -> str:
  """评估资产许可协议的商业变现风险，返回软提示文案（无风险时返回空字符串）。"""
  normalized = (license_type or "").strip().upper()
  if not normalized or normalized in COMMERCIAL_ALLOWED_LICENSES:
    return ""
  for forbidden in FORBIDDEN_LICENSE_PATTERNS:
    if re.search(rf"(^|[^A-Z]){forbidden}([^A-Z]|$)", normalized):
      return (
          f"风险提示：当前协议 ({license_type}) 含非商业 (NC) 限制，"
          "用于红果等商业分账平台大规模变现时存在合规风险，请自行评估。"
      )
  return f"提示：协议 ({license_type}) 未在默认商用白名单内，建议商用前核验授权条款。"


def validate_commercial_license(license_type: str) -> str:
  """校验并规范化资产许可协议。

  默认采用软提醒模式（`settings.strict_license_guard=False`），允许自由入库
  `CC-BY-NC-SA-4.0`（如 Fish Speech 官方权重）或 `FLUX.1-dev` 等资产，仅在
  响应层输出 `license_warning` 提示；当开启严格模式时才硬拦截抛出异常。

  Args:
    license_type: 协议标识字符串。

  Returns:
    规范化后的大写协议字符串。
  """
  normalized = (license_type or "").strip().upper()
  if not normalized:
    return "COMMERCIAL_OWNED"

  warning = get_license_risk_warning(normalized)
  if warning and settings.strict_license_guard:
    raise ValueError(f"商用版权合规拦截：{warning}")
  return normalized


ALLOWED_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp"})
MAX_IMAGE_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB


async def save_uploaded_image(file: UploadFile, subdir: str) -> str:
  """从 multipart 文件读取有界数据，校验图片并返回其相对媒体路径。"""
  # Starlette 已将大文件暂存到磁盘。多读一个字节即可判断超限，内存占用有界。
  content = await file.read(MAX_IMAGE_UPLOAD_BYTES + 1)
  if len(content) > MAX_IMAGE_UPLOAD_BYTES:
    raise HTTPException(413, detail="图片大小超过 15 MB 上限")
  return save_safe_image_bytes(original_filename=file.filename or "", content=content, subdir=subdir)


def _has_valid_image_magic(content: bytes) -> bool:
  """校验图片二进制头部魔数（PNG / JPEG / WebP），防范伪装脚本上传。"""
  if len(content) < 12:
    return False
  if content.startswith(b"\x89PNG\r\n\x1a\n"):
    return True
  if content.startswith(b"\xff\xd8\xff"):
    return True
  if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
    return True
  return False


def save_safe_image_bytes(
    *,
    original_filename: str,
    content: bytes,
    subdir: str,
) -> str:
  """安全校验并落盘上传的图片（演员定妆照 / 换装照 / 分镜关键帧首图）。

  Args:
    original_filename: 客户端原始文件名。
    content: 二进制图片内容。
    subdir: `backend/data/assets/` 下的子目录（如 `actors` / `outfits` / `keyframes`）。

  Returns:
    相对于 `settings.data_dir` 的 POSIX 路径字符串。
  """
  ext = Path(original_filename or "").suffix.lower()
  if ext not in ALLOWED_IMAGE_EXTENSIONS:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"不支持的图片格式 '{ext}'，仅允许 {sorted(ALLOWED_IMAGE_EXTENSIONS)}",
    )
  if not content or len(content) > MAX_IMAGE_UPLOAD_BYTES:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"图片大小非法（必须为 1B ~ {MAX_IMAGE_UPLOAD_BYTES // (1024 * 1024)}MB）",
    )
  if not _has_valid_image_magic(content):
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="图片文件头魔数校验失败：请上传真实的 PNG / JPEG / WebP 图片",
    )

  safe_subdir = re.sub(r"[^a-zA-Z0-9_\-/]", "", (subdir or "misc")).strip("/")
  target_dir = resolve_safe_path(f"assets/{safe_subdir}")
  target_dir.mkdir(parents=True, exist_ok=True)
  target_file = target_dir / f"{uuid.uuid4().hex}{ext}"
  target_file.write_bytes(content)
  return target_file.relative_to(settings.data_dir).as_posix()
