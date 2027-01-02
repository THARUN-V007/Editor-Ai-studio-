"""Safe remote asset URL validation & permitted media download importer (Phase 5B.3).

Security guarantees:
- Allows strictly http/https protocols only (blocks file://, ftp://, javascript:, etc.).
- Resolves hostnames and blocks loopback, private RFC1918, link-local/metadata
  (169.254.169.254), multicast, and unspecified IP ranges on BOTH initial and
  redirected URLs (SSRF defense).
- Enforces streaming download size cap and timeout.
- Validates MIME type / extension and actual PyAV/Pillow decodability.
- Distinguishes direct downloadable media from web/reference pages (never falsely
  claims a web page was downloaded as an asset).
- Stores under assets/imported/ with sanitized filenames, SHA-256 deduplication,
  and permission_status='verification_required'.
"""

from __future__ import annotations

import base64
import ipaddress
import mimetypes
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .registry import ALLOWED_EXTS, AssetRegistry, compute_file_sha256, probe_media_metadata

MAX_REMOTE_BYTES = 100 * 1024 * 1024  # 100 MB safety cap
SAFE_BASE_RE = re.compile(r"[^a-zA-Z0-9._-]+")
MIME_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}


def validate_public_http_url(url: str) -> tuple[bool, str]:
    """Validate URL scheme, hostname, and reject private/loopback/metadata IPs."""
    raw = url.strip()
    if not raw:
        return False, "URL cannot be empty."
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        return False, f"Unsupported URL scheme '{parsed.scheme}'. Only http and https are allowed."
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "URL is missing a valid hostname."
    if host in ("localhost", "ip6-localhost") or host.endswith(".local"):
        return False, f"Blocked local/internal host '{host}'."

    try:
        # Check literal IP first without DNS
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            return False, f"Blocked non-public IP destination '{ip}'."
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            return False, f"Could not resolve hostname '{host}': {exc}"
        for info in infos:
            ip_str = info[4][0]
            ip = ipaddress.ip_address(ip_str)
            if not ip.is_global:
                return False, f"Blocked redirect/host resolving to non-public IP '{ip_str}'."
    return True, "ok"


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ok, reason = validate_public_http_url(newurl)
        if not ok:
            raise urllib.error.URLError(f"Unsafe redirect blocked: {reason}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _is_direct_media_content_type(ct: str) -> bool:
    low = (ct or "").split(";", 1)[0].strip().lower()
    return low in MIME_TO_EXT or low.startswith(("image/", "video/", "audio/")) and "svg" not in low


def import_asset_from_url(
    workspace_root: Path,
    url: str,
    *,
    asset_type: str = "stock_video",
    classification: str = "illustrative",
    description: str = "",
    project_id: str | None = None,
    timeout_s: float = 15.0,
    max_seconds: float | None = None,
) -> dict[str, Any]:
    """Validate and download a permitted direct media URL into assets/imported/.

    If the URL points to a web page (e.g., HTML) rather than a direct media file,
    returns ok=False, link_kind='source_page' with clear manual-download guidance.
    """
    ok, reason = validate_public_http_url(url)
    if not ok:
        return {"ok": False, "link_kind": "blocked", "error": reason}

    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(url.strip(), headers={"User-Agent": "ai-video-editor/1.0 (media importer)"})
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            final_url = resp.geturl()
            ok_final, reason_final = validate_public_http_url(final_url)
            if not ok_final:
                return {"ok": False, "link_kind": "blocked", "error": f"Final URL blocked: {reason_final}"}

            ct = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if "text/html" in ct:
                return {
                    "ok": False,
                    "link_kind": "source_page",
                    "source_url": final_url,
                    "error": "This link is a web page, not a direct downloadable media file.",
                    "guidance": "Open the page in your browser, download a permitted image/video/GIF file, and use Upload File.",
                }
            if not _is_direct_media_content_type(ct):
                return {
                    "ok": False,
                    "link_kind": "unsupported_content_type",
                    "error": f"Unsupported remote Content-Type '{ct or 'unknown'}'. Only direct image/video/audio files are permitted.",
                }

            cl_hdr = resp.headers.get("Content-Length")
            if cl_hdr and cl_hdr.isdigit() and int(cl_hdr) > MAX_REMOTE_BYTES:
                return {"ok": False, "link_kind": "too_large", "error": "Remote file exceeds 100 MB safety limit."}

            parsed = urllib.parse.urlparse(final_url)
            base_name = Path(urllib.parse.unquote(parsed.path)).name or "imported_asset"
            base_name = SAFE_BASE_RE.sub("_", base_name)
            ext = Path(base_name).suffix.lower()
            if ext not in ALLOWED_EXTS:
                ext = MIME_TO_EXT.get(ct) or mimetypes.guess_extension(ct) or ""
                if ext not in ALLOWED_EXTS:
                    return {"ok": False, "link_kind": "unsupported_extension", "error": f"Unsupported media type '{ct}'."}
                base_name = f"{Path(base_name).stem}{ext}"

            dest_dir = (workspace_root / "assets" / "imported").resolve()
            dest_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = dest_dir / f".tmp_{base_name}"
            total = 0
            try:
                started = time.monotonic()
                with tmp_path.open("wb") as fh:
                    while True:
                        spent = time.monotonic() - started
                        share = total / int(cl_hdr) if cl_hdr and cl_hdr.isdigit() and int(cl_hdr) else 1.0
                        if max_seconds and (spent > max_seconds or (spent > 6 and share < 1 and spent > max_seconds * share)):  # it cannot arrive in time
                            raise ValueError(f"the server was too slow (over {max_seconds:.0f} s)")
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_REMOTE_BYTES:
                            raise ValueError("Remote download exceeded 100 MB safety limit.")
                        fh.write(chunk)

                # Probe decodability before keeping
                probe_media_metadata(tmp_path)
                sha = compute_file_sha256(tmp_path)
                final_path = dest_dir / f"{sha[:8]}_{base_name}"
                if not final_path.exists():
                    tmp_path.replace(final_path)
                else:
                    tmp_path.unlink(missing_ok=True)
            except Exception as exc:
                tmp_path.unlink(missing_ok=True)
                return {"ok": False, "link_kind": "invalid_media", "error": f"Downloaded file failed validation: {exc}"}

        reg = AssetRegistry(workspace_root)
        rec = reg.register_local_asset(
            final_path,
            asset_type=asset_type,
            description=description or f"Imported from {parsed.hostname}",
            source_provider=parsed.hostname or "remote_url",
            source_url=final_url,
            license_type="verification_required",
            permission_status="verification_required",
            classification=classification,
            approval_status="verification_required",
            project_id=project_id,
        )
        return {"ok": True, "link_kind": "direct_media", "asset": rec}
    except Exception as exc:
        return {"ok": False, "link_kind": "download_failed", "error": f"{type(exc).__name__}: {exc}"}


def import_uploaded_file_base64(
    workspace_root: Path,
    filename: str,
    content_b64: str,
    *,
    asset_type: str = "stock_video",
    classification: str = "illustrative",
    description: str = "",
    project_id: str | None = None,
) -> dict[str, Any]:
    """Accept a user-uploaded browser file (base64 JSON) without extra multipart deps."""
    safe_name = SAFE_BASE_RE.sub("_", Path(filename or "upload.bin").name)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_EXTS:
        return {"ok": False, "error": f"Unsupported file extension '{ext}'. Allowed: {sorted(ALLOWED_EXTS)}"}
    raw_b64 = content_b64.split(",", 1)[1] if ("," in content_b64 and content_b64.startswith("data:")) else content_b64
    try:
        data = base64.b64decode(raw_b64, validate=True)
    except Exception as exc:
        return {"ok": False, "error": f"Invalid base64 upload payload: {exc}"}
    if not data or len(data) > MAX_REMOTE_BYTES:
        return {"ok": False, "error": "Uploaded file is empty or exceeds 100 MB safety limit."}

    dest_dir = (workspace_root / "assets" / "uploaded").resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_dir / f".tmp_{safe_name}"
    try:
        tmp_path.write_bytes(data)
        probe_media_metadata(tmp_path)
        sha = compute_file_sha256(tmp_path)
        final_path = dest_dir / f"{sha[:8]}_{safe_name}"
        if not final_path.exists():
            tmp_path.replace(final_path)
        else:
            tmp_path.unlink(missing_ok=True)
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        return {"ok": False, "error": f"Uploaded file failed media validation: {exc}"}

    reg = AssetRegistry(workspace_root)
    rec = reg.register_local_asset(
        final_path,
        asset_type=asset_type,
        description=description or f"Uploaded local asset ({safe_name})",
        source_provider="user_upload",
        license_type="user_provided",
        permission_status="verification_required",
        classification=classification,
        approval_status="verification_required",
        project_id=project_id,
    )
    return {"ok": True, "asset": rec}
