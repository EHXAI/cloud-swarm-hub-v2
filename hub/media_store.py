"""Disk-backed Media Store for Cloud Swarm Hub Cinema Studio v3.

Strict invariant (Cinema v3 Architecture):
- The VPS NEVER runs ffmpeg, ffprobe, frame extraction, transcoding, or final assembly.
- The Media Store handles ONLY resumable chunked transfer, magic-byte & size/hash
  verification, scoped project-bound tickets, and anti-SSRF URL import.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import os
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

ALLOWED_EXTENSIONS_BY_KIND: dict[str, set[str]] = {
    "video": {".mp4", ".mov", ".webm", ".mkv"},
    "image": {".png", ".jpg", ".jpeg", ".webp"},
    "audio": {".wav", ".mp3", ".aac", ".m4a", ".ogg"},
    "subtitle": {".srt", ".vtt", ".ass"},
    "contact_sheet": {".jpg", ".jpeg", ".png", ".webp"},
    "render_bundle": {".json", ".zip", ".tar", ".gz", ".tgz"},
}

MIME_BY_EXTENSION: dict[str, str] = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".aac": "audio/aac",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".srt": "application/x-subrip",
    ".vtt": "text/vtt",
    ".ass": "text/plain",
    ".json": "application/json",
    ".zip": "application/zip",
    ".tar": "application/x-tar",
    ".gz": "application/gzip",
    ".tgz": "application/gzip",
}

MAX_CHUNK_BYTES = 2 * 1024 * 1024  # 2 MiB per SSH-RPC / HTTP chunk


def sanitize_filename(name: str) -> str:
    raw = os.path.basename(str(name or "").replace("\\", "/").strip())
    cleaned = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in raw)
    cleaned = cleaned.lstrip(".")
    if not cleaned:
        raise ValueError("Invalid media filename.")
    return cleaned[:160]


def validate_magic_bytes(kind: str, filename: str, head: bytes) -> None:
    """Validate binary file signature so corrupt/forged payloads are rejected early."""
    if not head:
        raise ValueError("Empty media file.")
    ext = Path(filename).suffix.lower()
    allowed = ALLOWED_EXTENSIONS_BY_KIND.get(kind)
    if allowed and ext not in allowed:
        raise ValueError(f"Extension '{ext}' is not allowed for media kind '{kind}'.")

    if kind == "video":
        if ext in {".mp4", ".mov"}:
            # ISO Base Media File Format has 'ftyp' at byte offset 4 (or nearby in box header)
            if len(head) < 12 or b"ftyp" not in head[:32]:
                raise ValueError("Invalid MP4/MOV container header (missing 'ftyp' box).")
        elif ext in {".webm", ".mkv"}:
            if not head.startswith(b"\x1a\x45\xdf\xa3"):
                raise ValueError("Invalid WebM/MKV EBML header.")
    elif kind in {"image", "contact_sheet"}:
        if ext == ".png" and not head.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Invalid PNG header.")
        elif ext in {".jpg", ".jpeg"} and not head.startswith(b"\xff\xd8\xff"):
            raise ValueError("Invalid JPEG header.")
        elif ext == ".webp" and not (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
            raise ValueError("Invalid WebP header.")
    elif kind == "audio":
        if ext == ".wav" and not (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE"):
            raise ValueError("Invalid WAV header.")
        elif ext == ".mp3" and not (head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)):
            raise ValueError("Invalid MP3 header.")
        elif ext == ".ogg" and not head.startswith(b"OggS"):
            raise ValueError("Invalid OGG header.")
        elif ext == ".m4a" and (len(head) < 12 or b"ftyp" not in head[:32]):
            raise ValueError("Invalid M4A header.")
    elif kind == "render_bundle":
        if ext == ".zip" and not head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            raise ValueError("Invalid ZIP header.")
        elif ext in {".gz", ".tgz"} and not head.startswith(b"\x1f\x8b"):
            raise ValueError("Invalid GZIP header.")
        elif ext == ".json":
            stripped = head.lstrip()
            if not stripped.startswith((b"{", b"[")):
                raise ValueError("Invalid JSON render bundle header.")
    elif kind == "subtitle":
        if b"\x00" in head:
            raise ValueError("Subtitle file must be UTF-8 text without null bytes.")


def infer_mime_type(filename: str, fallback: str = "application/octet-stream") -> str:
    ext = Path(filename).suffix.lower()
    return MIME_BY_EXTENSION.get(ext, fallback)


def _is_forbidden_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_source_url(
    url: str,
    resolver: Callable[..., list[Any]] = socket.getaddrinfo,
) -> tuple[str, list[str]]:
    """Validate source_url against SSRF (scheme + real DNS IP check, no private/local IPs)."""
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("source_url must use http or https scheme.")
    if not parsed.hostname:
        raise ValueError("source_url must contain a valid hostname.")
    if parsed.username or parsed.password:
        raise ValueError("Embedded credentials in source_url are forbidden.")

    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError(f"Forbidden source_url host '{host}'.")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addr_infos = resolver(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Could not resolve source_url host '{host}': {exc}") from exc

    ips: list[str] = []
    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        if _is_forbidden_ip(ip_str):
            raise ValueError(f"SSRF protection blocked non-public IP '{ip_str}' for host '{host}'.")
        if ip_str not in ips:
            ips.append(ip_str)
    if not ips:
        raise ValueError(f"No public IP resolved for host '{host}'.")
    return parsed.geturl(), ips


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"Automatic redirect blocked by Cinema import policy (HTTP {code})",
            headers,
            fp,
        )


def _build_pinned_opener(pinned_ip: str, original_host: str) -> urllib.request.OpenerDirector:
    """Build a urllib opener that connects directly to the verified public IP while keeping Host/SNI."""

    class _PinnedHTTPConnection(http.client.HTTPConnection):
        def connect(self) -> None:
            self.sock = socket.create_connection((pinned_ip, self.port), self.timeout)

    class _PinnedHTTPSConnection(http.client.HTTPSConnection):
        def connect(self) -> None:
            raw_sock = socket.create_connection((pinned_ip, self.port), self.timeout)
            ctx = self._context if getattr(self, "_context", None) else ssl.create_default_context()
            self.sock = ctx.wrap_socket(raw_sock, server_hostname=original_host)

    class _PinnedHTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(_PinnedHTTPConnection, req)

    class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(_PinnedHTTPSConnection, req)

    return urllib.request.build_opener(_NoRedirectHandler(), _PinnedHTTPHandler(), _PinnedHTTPSHandler())


class MediaStore:
    """Filesystem storage manager for chunked resumable media assets (zero rendering on VPS)."""

    def __init__(self, root_dir: Path, max_media_bytes: int = 85_000_000) -> None:
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.max_media_bytes = max(1024, int(max_media_bytes))

    def _safe_segment(self, seg: str) -> str:
        clean = "".join(ch for ch in str(seg or "") if ch.isalnum() or ch in "._-")
        if not clean or clean in {".", ".."} or "/" in clean or "\\" in clean:
            raise ValueError(f"Invalid storage path segment: {seg!r}")
        return clean

    def asset_path(self, project_id: str, asset_id: str, filename: str) -> Path:
        pdir = self.root_dir / self._safe_segment(project_id)
        pdir.mkdir(parents=True, exist_ok=True)
        safe_name = sanitize_filename(filename)
        safe_aid = self._safe_segment(asset_id)
        target = (pdir / f"{safe_aid}_{safe_name}").resolve()
        if not str(target).startswith(str(self.root_dir.resolve())):
            raise ValueError("Media path escaped media root.")
        return target

    def init_file(self, path: Path, expected_size_bytes: int | None = None) -> int:
        if expected_size_bytes is not None:
            if expected_size_bytes <= 0:
                raise ValueError("expected_size_bytes must be positive.")
            if expected_size_bytes > self.max_media_bytes:
                raise ValueError(
                    f"File size {expected_size_bytes} exceeds SWARM_MAX_MEDIA_BYTES ({self.max_media_bytes})."
                )
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(b"")
        return path.stat().st_size

    def write_chunk(
        self,
        path: Path,
        offset: int,
        chunk_bytes: bytes,
        expected_size_bytes: int | None = None,
    ) -> int:
        if offset < 0:
            raise ValueError("Chunk offset must be >= 0.")
        if len(chunk_bytes) > MAX_CHUNK_BYTES:
            raise ValueError(f"Chunk exceeds MAX_CHUNK_BYTES ({MAX_CHUNK_BYTES}).")
        path.parent.mkdir(parents=True, exist_ok=True)
        current_size = path.stat().st_size if path.exists() else 0
        if offset > current_size:
            raise ValueError(
                f"Chunk offset {offset} is beyond current received_bytes {current_size} (resume from {current_size})."
            )
        new_end = offset + len(chunk_bytes)
        if new_end > self.max_media_bytes:
            raise ValueError(
                f"Upload exceeds SWARM_MAX_MEDIA_BYTES ({self.max_media_bytes})."
            )
        if expected_size_bytes is not None and new_end > expected_size_bytes:
            raise ValueError(
                f"Upload byte end {new_end} exceeds expected_size_bytes {expected_size_bytes}."
            )
        mode = "r+b" if path.exists() else "wb"
        with path.open(mode) as fh:
            fh.seek(offset)
            fh.write(chunk_bytes)
        return path.stat().st_size

    def write_chunk_b64(
        self,
        path: Path,
        offset: int,
        data_b64: str,
        expected_size_bytes: int | None = None,
    ) -> int:
        try:
            raw = base64.b64decode(data_b64.encode("ascii"), validate=True)
        except Exception as exc:
            raise ValueError(f"Invalid base64 chunk payload: {exc}") from exc
        return self.write_chunk(path, offset, raw, expected_size_bytes=expected_size_bytes)

    def complete_file(
        self,
        path: Path,
        kind: str,
        filename: str,
        expected_sha256: str | None = None,
        expected_size_bytes: int | None = None,
    ) -> tuple[int, str]:
        if not path.is_file():
            raise ValueError("Media file does not exist on disk.")
        size = path.stat().st_size
        if size <= 0:
            raise ValueError("Cannot complete empty media file.")
        if size > self.max_media_bytes:
            raise ValueError(f"File size {size} exceeds SWARM_MAX_MEDIA_BYTES ({self.max_media_bytes}).")
        if expected_size_bytes is not None and size != expected_size_bytes:
            raise ValueError(
                f"Incomplete media file: received {size} bytes, expected {expected_size_bytes} bytes."
            )

        hasher = hashlib.sha256()
        head = b""
        with path.open("rb") as fh:
            while True:
                buf = fh.read(262144)
                if not buf:
                    break
                if len(head) < 64:
                    head += buf[: 64 - len(head)]
                hasher.update(buf)
        validate_magic_bytes(kind, filename, head)
        digest = hasher.hexdigest()
        if expected_sha256 and digest.lower() != expected_sha256.strip().lower():
            raise ValueError(
                f"SHA-256 mismatch: expected {expected_sha256.lower()}, computed {digest}."
            )
        return size, digest

    def read_chunk(self, path: Path, offset: int = 0, length: int = 524288) -> dict[str, Any]:
        if not path.is_file():
            raise FileNotFoundError("Media file not found on disk.")
        if offset < 0:
            raise ValueError("offset must be >= 0.")
        clamped = max(1, min(int(length), MAX_CHUNK_BYTES))
        total_size = path.stat().st_size
        with path.open("rb") as fh:
            fh.seek(offset)
            raw = fh.read(clamped)
        next_offset = offset + len(raw)
        return {
            "offset": offset,
            "length": len(raw),
            "total_size": total_size,
            "eof": next_offset >= total_size,
            "next_offset": next_offset,
            "data_b64": base64.b64encode(raw).decode("ascii"),
        }

    def fetch_from_public_url(
        self,
        url: str,
        dest_path: Path,
        kind: str,
        filename: str,
        timeout: float = 30.0,
        resolver: Callable[..., list[Any]] = socket.getaddrinfo,
        opener: urllib.request.OpenerDirector | None = None,
    ) -> tuple[int, str]:
        """Download an online file strictly from a verified public IP without redirects."""
        clean_url, ips = validate_public_source_url(url, resolver=resolver)
        parsed = urllib.parse.urlparse(clean_url)
        original_host = (parsed.hostname or "").strip().lower()
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(
            clean_url,
            headers={"User-Agent": "CloudSwarmHub-Cinema/5.0", "Host": parsed.netloc},
            method="GET",
        )
        effective_opener = opener or _build_pinned_opener(ips[0], original_host)
        total = 0
        hasher = hashlib.sha256()
        head = b""
        tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
        try:
            try:
                resp_cm = effective_opener.open(req, timeout=timeout)
            except urllib.error.HTTPError as exc:
                if 300 <= exc.code < 400:
                    raise ValueError(f"Redirects are blocked for source_url imports (HTTP {exc.code}).") from exc
                raise ValueError(f"Source URL returned HTTP {exc.code}.") from exc
            with resp_cm as resp:
                status = getattr(resp, "status", 200)
                if status >= 300:
                    raise ValueError(f"Source URL returned non-2xx HTTP {status} (redirects disabled).")
                cl = resp.headers.get("Content-Length") if resp.headers else None
                if cl and cl.isdigit() and int(cl) > self.max_media_bytes:
                    raise ValueError(
                        f"Remote file Content-Length {cl} exceeds SWARM_MAX_MEDIA_BYTES ({self.max_media_bytes})."
                    )
                with tmp_path.open("wb") as out:
                    while True:
                        buf = resp.read(131072)
                        if not buf:
                            break
                        total += len(buf)
                        if total > self.max_media_bytes:
                            raise ValueError(
                                f"Remote file exceeded SWARM_MAX_MEDIA_BYTES ({self.max_media_bytes})."
                            )
                        if len(head) < 64:
                            head += buf[: 64 - len(head)]
                        hasher.update(buf)
                        out.write(buf)
            if total <= 0:
                raise ValueError("Remote URL returned empty body.")
            validate_magic_bytes(kind, filename, head)
            tmp_path.replace(dest_path)
            return total, hasher.hexdigest()
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def delete_file(self, path: Path) -> bool:
        if path.exists():
            try:
                path.unlink()
                return True
            except OSError:
                return False
        return False
