#!/usr/bin/env python3
"""Zero-dependency stdlib media helper for Cloud Swarm Hub Cinema Studio v3.

Runs EXCLUSIVELY on allowed cloud worker nodes (Muse AI / Antigravity Cloud Remote
Agents) — NEVER on the VPS! Provides:
- `probe`: verify local ffmpeg/ffprobe/Persian fonts/sample render and report to Hub.
- `push-file`: resumable chunked upload over Locked SSH-RPC or HTTP with SHA-256 check.
- `pull-file`: resumable chunked download with SHA-256 verification.
- `preflight`: local ffprobe + black/freeze detection + 12-frame contact sheet & keyframes.
- `run-render-bundle`: execute Gemini/Muse render bundles in an isolated temp dir with
  all Swarm/GitHub credentials scrubbed from the child process environment.
- `extract-edit-window`: 0-indexed frame-exact segment + boundary frame extraction.
- `assemble-timeline`: local FFmpeg concatenation + -14 LUFS loudness normalization.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from swarm_client import SwarmClient  # noqa: E402

SCRUBBED_ENV_KEYS = frozenset(
    {
        "SWARM_API_TOKEN",
        "SWARM_CINEMA_TOKEN",
        "SWARM_SSH_PASSWORD",
        "SWARM_SSH_KEY",
        "SWARM_SSH_TARGET",
        "_SWARM_ASKPASS_SECRET",
        "GITHUB_TOKEN",
        "EHXAI_GITHUB_TOKEN",
        "GH_TOKEN",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    }
)

PERSIAN_FONT_CANDIDATES = (
    "vazirmatn",
    "vazir",
    "sahel",
    "shabnam",
    "iransans",
    "noto naskh arabic",
    "noto sans arabic",
    "tahoma",
    "dejavu sans",
)


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def scrubbed_render_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a clean environment dict with all Swarm/API/SSH secrets removed."""
    source = dict(os.environ if base_env is None else base_env)
    cleaned: dict[str, str] = {}
    for k, v in source.items():
        ku = k.upper()
        if ku in SCRUBBED_ENV_KEYS:
            continue
        if ku.startswith("SWARM_") or ku.endswith("_TOKEN") or ku.endswith("_SECRET") or ku.endswith("_PASSWORD"):
            continue
        cleaned[k] = v
    return cleaned


def compute_frame_window(start_sec: float, end_sec: float, fps: int = 24) -> dict[str, Any]:
    if end_sec <= start_sec:
        raise ValueError("end_sec must be greater than start_sec.")
    start_frame = max(0, int(round(start_sec * fps)))
    end_frame = max(start_frame, int(round(end_sec * fps)) - 1)
    return {
        "fps": fps,
        "start_sec": start_sec,
        "end_sec": end_sec,
        "start_frame": start_frame,
        "end_frame": end_frame,
        "frame_count": (end_frame - start_frame) + 1,
        "prev_boundary_frame": max(0, start_frame - 1),
        "next_boundary_frame": end_frame + 1,
    }


def detect_persian_font() -> tuple[bool, str | None]:
    fc_list = shutil.which("fc-list")
    if not fc_list:
        return (False, None)
    try:
        proc = subprocess.run(
            [fc_list, ":", "family", "file"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            return (False, None)
        for line in proc.stdout.splitlines():
            low = line.lower()
            for cand in PERSIAN_FONT_CANDIDATES:
                if cand in low:
                    return (True, line.strip()[:160])
    except Exception:
        return (False, None)
    return (False, None)


def detect_animation_and_browser_tools() -> tuple[bool, bool, list[str]]:
    """Detect browser, WebGL, and animation tooling available on the cloud media node (v5 Page 9)."""
    browser_bins = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "firefox")
    browser_ok = any(bool(shutil.which(b)) for b in browser_bins)
    tools: list[str] = []
    if shutil.which("manim"):
        tools.append("manim")
    if shutil.which("npx") or shutil.which("remotion"):
        tools.append("remotion_cli")
    if shutil.which("playwright"):
        tools.append("playwright")
        browser_ok = True
    for mod_name, label in (("PIL", "pillow"), ("cairo", "pycairo"), ("playwright", "playwright_py"), ("manim", "manim_py")):
        try:
            __import__(mod_name)
            if label not in tools:
                tools.append(label)
            if mod_name == "playwright":
                browser_ok = True
        except Exception:
            pass
    # WebGL is available when a headless Chromium/Chrome binary is present (SwiftShader/ANGLE)
    webgl_ok = any(bool(shutil.which(b)) for b in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"))
    return (browser_ok, webgl_ok, tools)


def probe_local_capabilities() -> dict[str, Any]:
    """Run v5 Page 9 zero-generator capability probe: code + Persian text + audio + disk + browser/WebGL."""
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    ffmpeg_ok = bool(ffmpeg_bin)
    ffprobe_ok = bool(ffprobe_bin)
    persian_ok, persian_font = detect_persian_font()
    browser_ok, webgl_ok, animation_tools = detect_animation_and_browser_tools()
    free_disk_mb: int | None = None
    try:
        usage = shutil.disk_usage(tempfile.gettempdir())
        free_disk_mb = int(usage.free // (1024 * 1024))
    except Exception:
        free_disk_mb = None

    sample_render_ms: int | None = None
    mp4_ok = False
    audio_sample_ok = False

    if ffmpeg_bin:
        with tempfile.TemporaryDirectory(prefix="swarm_probe_") as td:
            out_mp4 = Path(td) / "probe.mp4"
            t0 = time.monotonic()
            try:
                cmd = [
                    ffmpeg_bin,
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=0x111827:s=640x360:d=1:r=24",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=1",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "96k",
                    "-shortest",
                    "-movflags",
                    "+faststart",
                    str(out_mp4),
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
                if proc.returncode == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 100:
                    sample_render_ms = int((time.monotonic() - t0) * 1000)
                    mp4_ok = True
                    audio_sample_ok = True
                else:
                    # Fallback video-only probe if audio encoder missing
                    proc2 = subprocess.run(
                        [
                            ffmpeg_bin,
                            "-y",
                            "-f",
                            "lavfi",
                            "-i",
                            "color=c=0x111827:s=640x360:d=1:r=24",
                            "-c:v",
                            "libx264",
                            "-pix_fmt",
                            "yuv420p",
                            "-movflags",
                            "+faststart",
                            str(out_mp4),
                        ],
                        capture_output=True,
                        text=True,
                        timeout=20,
                    )
                    if proc2.returncode == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 100:
                        sample_render_ms = int((time.monotonic() - t0) * 1000)
                        mp4_ok = True
            except Exception:
                mp4_ok = False

    return {
        "ffmpeg_ok": ffmpeg_ok,
        "ffprobe_ok": ffprobe_ok,
        "audio_sample_ok": audio_sample_ok,
        "mp4_transfer_ok": mp4_ok,
        "persian_font_ok": persian_ok,
        "browser_ok": browser_ok,
        "webgl_ok": webgl_ok,
        "animation_tool_ok": bool(animation_tools),
        "animation_tools": animation_tools,
        "free_disk_mb": free_disk_mb,
        "sample_render_ms": sample_render_ms,
        "max_resolution": "1920x1080" if mp4_ok else None,
        "font_name": persian_font,
        "notes": f"font={persian_font}; tools={','.join(animation_tools)}" if (persian_font or animation_tools) else None,
    }


def push_file_resumable(
    client: SwarmClient,
    project_id: str,
    file_path: Path,
    kind: str = "video",
    asset_id: str | None = None,
    shot_id: str | None = None,
    revision_id: str | None = None,
    take_attempt_id: str | None = None,
    agent_id: str | None = None,
    chunk_bytes: int = 262144,
    max_retries: int = 4,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resumable chunked media upload over SSH-RPC or HTTP with SHA-256 verification."""
    if not file_path.is_file():
        raise FileNotFoundError(f"Media file not found: {file_path}")
    total_size = file_path.stat().st_size
    digest = compute_sha256(file_path)

    init_body: dict[str, Any] = {
        "project_id": project_id,
        "filename": file_path.name,
        "kind": kind,
        "expected_size_bytes": total_size,
        "expected_sha256": digest,
        "metadata": metadata or {},
    }
    if asset_id:
        init_body["asset_id"] = asset_id
    if shot_id:
        init_body["shot_id"] = shot_id
    if revision_id:
        init_body["revision_id"] = revision_id
    if take_attempt_id:
        init_body["take_attempt_id"] = take_attempt_id
    if agent_id:
        init_body["agent_id"] = agent_id

    init_res = client.invoke(
        ["media-push", "--action", "init"],
        "POST",
        "/api/cinema/media/push/init",
        init_body,
    )
    asset = init_res["asset"]
    aid = asset["id"]
    if asset.get("status") == "complete":
        return asset

    offset = int(asset.get("received_bytes") or 0)
    with file_path.open("rb") as fh:
        while offset < total_size:
            fh.seek(offset)
            chunk = fh.read(chunk_bytes)
            if not chunk:
                break
            chunk_body = {
                "asset_id": aid,
                "offset": offset,
                "data_b64": base64.b64encode(chunk).decode("ascii"),
            }
            attempt = 0
            while True:
                try:
                    c_res = client.invoke(
                        ["media-push", "--action", "chunk"],
                        "POST",
                        "/api/cinema/media/push/chunk",
                        chunk_body,
                        timeout=90.0,
                    )
                    offset = int(c_res["received_bytes"])
                    break
                except Exception:
                    attempt += 1
                    if attempt >= max_retries:
                        raise
                    time.sleep(min(4.0, 0.5 * (2 ** (attempt - 1))))
                    # Re-sync exact byte offset from hub before retrying
                    info = client.invoke(
                        ["media-info", "--asset-id", aid],
                        "GET",
                        f"/api/cinema/media/{urllib.parse.quote(aid)}/info",
                    )
                    offset = int(info.get("received_bytes") or 0)
                    if info.get("status") == "complete":
                        return info
                    break

    complete_body = {
        "asset_id": aid,
        "expected_sha256": digest,
        "metadata": metadata or {},
    }
    return client.invoke(
        ["media-push", "--action", "complete"],
        "POST",
        "/api/cinema/media/push/complete",
        complete_body,
    )


def pull_file_resumable(
    client: SwarmClient,
    asset_id: str,
    out_path: Path,
    chunk_bytes: int = 524288,
    max_retries: int = 4,
) -> dict[str, Any]:
    """Resumable chunked media download verifying SHA-256 before committing output."""
    info = client.invoke(
        ["media-info", "--asset-id", asset_id],
        "GET",
        f"/api/cinema/media/{urllib.parse.quote(asset_id)}/info",
    )
    expected_sha = info.get("sha256")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = out_path.with_suffix(out_path.suffix + ".part")
    offset = part_path.stat().st_size if part_path.exists() else 0

    with part_path.open("r+b" if part_path.exists() else "wb") as fh:
        fh.seek(offset)
        while True:
            attempt = 0
            while True:
                try:
                    qs = urllib.parse.urlencode({"offset": offset, "length": chunk_bytes})
                    res = client.invoke(
                        [
                            "media-pull",
                            "--asset-id",
                            asset_id,
                            "--offset",
                            str(offset),
                            "--length",
                            str(chunk_bytes),
                        ],
                        "GET",
                        f"/api/cinema/media/{urllib.parse.quote(asset_id)}/chunk?{qs}",
                        timeout=90.0,
                    )
                    break
                except Exception:
                    attempt += 1
                    if attempt >= max_retries:
                        raise
                    time.sleep(min(4.0, 0.5 * (2 ** (attempt - 1))))

            raw = base64.b64decode(res.get("data_b64") or "")
            if raw:
                fh.write(raw)
                offset = int(res.get("next_offset", offset + len(raw)))
            if res.get("eof") or not raw:
                break

    actual_sha = compute_sha256(part_path)
    if expected_sha and actual_sha != expected_sha:
        part_path.unlink(missing_ok=True)
        raise ValueError(
            f"SHA-256 mismatch after download: expected {expected_sha}, got {actual_sha}."
        )
    part_path.replace(out_path)
    return {
        "asset_id": asset_id,
        "path": str(out_path),
        "size_bytes": out_path.stat().st_size,
        "sha256": actual_sha,
    }


def preflight_media(file_path: Path, out_dir: Path) -> dict[str, Any]:
    """Run local ffprobe + black/freeze checks + 12-frame contact sheet & keyframes."""
    if not file_path.is_file():
        return {"technical_ok": False, "reason": "file_not_found", "defects": ["file_not_found"]}
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    if not ffmpeg_bin or not ffprobe_bin:
        return {
            "technical_ok": False,
            "reason": "ffmpeg_or_ffprobe_unavailable",
            "defects": ["ffmpeg_or_ffprobe_unavailable"],
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    probe_proc = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(file_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if probe_proc.returncode != 0:
        return {"technical_ok": False, "reason": "ffprobe_failed", "defects": ["ffprobe_failed"]}

    probe_json = json.loads(probe_proc.stdout or "{}")
    streams = probe_json.get("streams") or []
    vstreams = [s for s in streams if s.get("codec_type") == "video"]
    astreams = [s for s in streams if s.get("codec_type") == "audio"]
    fmt = probe_json.get("format") or {}
    duration = float(fmt.get("duration") or 0.0)
    defects: list[str] = []

    if not vstreams or duration <= 0.1:
        defects.append("no_valid_video_stream")

    # Black & freeze frame detection
    bf_proc = subprocess.run(
        [
            ffmpeg_bin,
            "-i",
            str(file_path),
            "-vf",
            "blackdetect=d=0.4:pix_th=0.10,freezedetect=n=0.003:d=1.0",
            "-an",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    stderr = bf_proc.stderr or ""
    black_hits = re.findall(r"black_duration:([0-9.]+)", stderr)
    freeze_hits = re.findall(r"freeze_duration:([0-9.]+)", stderr)
    if black_hits:
        defects.append(f"black_segments:{len(black_hits)}")
    if freeze_hits:
        defects.append(f"freeze_segments:{len(freeze_hits)}")

    # Extract 12-frame contact sheet + start/end keyframes + 480p preview
    contact_sheet = out_dir / "contact_sheet.jpg"
    start_kf = out_dir / "start_keyframe.png"
    end_kf = out_dir / "end_keyframe.png"
    preview_mp4 = out_dir / "preview_480p.mp4"

    fps_sample = max(0.2, 12.0 / max(duration, 1.0))
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-i",
            str(file_path),
            "-vf",
            f"fps={fps_sample:.4f},scale=320:-1,tile=4x3",
            "-frames:v",
            "1",
            str(contact_sheet),
        ],
        capture_output=True,
        timeout=45,
    )
    subprocess.run(
        [ffmpeg_bin, "-y", "-i", str(file_path), "-frames:v", "1", str(start_kf)],
        capture_output=True,
        timeout=30,
    )
    end_seek = max(0.0, duration - 0.1)
    subprocess.run(
        [ffmpeg_bin, "-y", "-ss", f"{end_seek:.3f}", "-i", str(file_path), "-frames:v", "1", str(end_kf)],
        capture_output=True,
        timeout=30,
    )
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-i",
            str(file_path),
            "-vf",
            "scale=-2:480",
            "-c:v",
            "libx264",
            "-crf",
            "28",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            str(preview_mp4),
        ],
        capture_output=True,
        timeout=90,
    )

    v0 = vstreams[0] if vstreams else {}
    return {
        "technical_ok": len(defects) == 0,
        "defects": defects,
        "metadata": {
            "duration_sec": round(duration, 3),
            "width": v0.get("width"),
            "height": v0.get("height"),
            "video_codec": v0.get("codec_name"),
            "audio_codec": astreams[0].get("codec_name") if astreams else None,
            "has_audio": bool(astreams),
            "size_bytes": file_path.stat().st_size,
        },
        "contact_sheet_path": str(contact_sheet) if contact_sheet.is_file() else None,
        "start_keyframe_path": str(start_kf) if start_kf.is_file() else None,
        "end_keyframe_path": str(end_kf) if end_kf.is_file() else None,
        "preview_path": str(preview_mp4) if preview_mp4.is_file() else None,
    }


def run_render_bundle(
    bundle_path: Path,
    out_dir: Path,
    entrypoint: str = "render.py",
    timeout: int = 300,
) -> dict[str, Any]:
    """Execute a code render bundle in an isolated temp dir with all secrets stripped."""
    if not bundle_path.is_file():
        raise FileNotFoundError(f"Render bundle not found: {bundle_path}")
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="swarm_render_") as td:
        work = Path(td)
        if bundle_path.suffix.lower() == ".zip":
            with zipfile.ZipFile(bundle_path, "r") as zf:
                for member in zf.infolist():
                    norm = Path(member.filename)
                    if norm.is_absolute() or ".." in norm.parts:
                        raise ValueError(f"Unsafe path in render bundle zip: {member.filename}")
                zf.extractall(work)
            entry_file = work / entrypoint
        else:
            entry_file = work / bundle_path.name
            shutil.copy2(bundle_path, entry_file)

        if not entry_file.is_file():
            raise FileNotFoundError(f"Entrypoint '{entrypoint}' not found in render bundle.")

        clean_env = scrubbed_render_env()
        clean_env["SWARM_RENDER_OUT_DIR"] = str(out_dir.resolve())
        cmd = [sys.executable, str(entry_file), "--out-dir", str(out_dir.resolve())]
        proc = subprocess.run(
            cmd,
            cwd=str(work),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    duration_ms = int((time.monotonic() - t0) * 1000)
    mp4s = sorted(out_dir.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "duration_ms": duration_ms,
        "output_path": str(mp4s[0]) if mp4s else None,
        "stdout": (proc.stdout or "")[-4000:],
        "stderr": (proc.stderr or "")[-4000:],
    }


def extract_edit_window(
    file_path: Path,
    start_sec: float,
    end_sec: float,
    fps: int,
    out_dir: Path,
) -> dict[str, Any]:
    window = compute_frame_window(start_sec, end_sec, fps=fps)
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {"ok": False, "reason": "ffmpeg_unavailable", "window": window}
    out_dir.mkdir(parents=True, exist_ok=True)
    seg_path = out_dir / "edit_segment.mp4"
    prev_png = out_dir / "boundary_prev.png"
    next_png = out_dir / "boundary_next.png"
    audio_wav = out_dir / "original_audio.wav"

    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-ss",
            f"{start_sec:.6f}",
            "-to",
            f"{end_sec:.6f}",
            "-i",
            str(file_path),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(seg_path),
        ],
        capture_output=True,
        timeout=90,
    )
    prev_ts = window["prev_boundary_frame"] / float(fps)
    next_ts = window["next_boundary_frame"] / float(fps)
    subprocess.run(
        [ffmpeg_bin, "-y", "-ss", f"{prev_ts:.6f}", "-i", str(file_path), "-frames:v", "1", str(prev_png)],
        capture_output=True,
        timeout=30,
    )
    subprocess.run(
        [ffmpeg_bin, "-y", "-ss", f"{next_ts:.6f}", "-i", str(file_path), "-frames:v", "1", str(next_png)],
        capture_output=True,
        timeout=30,
    )
    subprocess.run(
        [ffmpeg_bin, "-y", "-i", str(file_path), "-vn", "-acodec", "pcm_s16le", str(audio_wav)],
        capture_output=True,
        timeout=60,
    )
    return {
        "ok": seg_path.is_file(),
        "window": window,
        "segment_path": str(seg_path) if seg_path.is_file() else None,
        "prev_boundary_path": str(prev_png) if prev_png.is_file() else None,
        "next_boundary_path": str(next_png) if next_png.is_file() else None,
        "original_audio_path": str(audio_wav) if audio_wav.is_file() else None,
    }


def assemble_timeline(manifest_path: Path, out_path: Path) -> dict[str, Any]:
    """Assemble ordered timeline segments on cloud media node (NEVER VPS).

    Supports one-take multi-cut manifests where multiple timeline segments point to
    ONE shared raw clip with different `[source_in_sec, source_out_sec]` and optional
    `crop_transform` (`w`, `h`, `x`, `y` or `zoom`), followed by `-14 LUFS` loudnorm.
    """
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {"ok": False, "reason": "ffmpeg_unavailable"}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    clips = manifest.get("clips") or manifest.get("segments") or []
    if not clips:
        raise ValueError("Assembly manifest requires a non-empty 'clips' or 'segments' list.")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="swarm_asm_") as td:
        tdir = Path(td)
        concat_file = tdir / "concat.txt"
        lines = []
        for idx, c in enumerate(clips):
            if isinstance(c, dict):
                cpath = Path(c["path"]).resolve()
                in_sec = c.get("source_in_sec")
                out_sec = c.get("source_out_sec")
                crop = c.get("crop_transform")
            else:
                cpath = Path(str(c)).resolve()
                in_sec = None
                out_sec = None
                crop = None
            if not cpath.is_file():
                raise FileNotFoundError(f"Clip missing: {cpath}")

            target_clip = cpath
            if in_sec is not None or out_sec is not None or crop:
                sliced = tdir / f"seg_{idx:03d}.mp4"
                scmd = [ffmpeg_bin, "-y"]
                if in_sec is not None:
                    scmd.extend(["-ss", f"{float(in_sec):.6f}"])
                if out_sec is not None:
                    scmd.extend(["-to", f"{float(out_sec):.6f}"])
                scmd.extend(["-i", str(cpath)])
                if isinstance(crop, dict) and crop:
                    if all(k in crop for k in ("w", "h", "x", "y")):
                        vf = f"crop={crop['w']}:{crop['h']}:{crop['x']}:{crop['y']}"
                    elif "zoom" in crop and float(crop["zoom"]) > 1.0:
                        z = float(crop["zoom"])
                        vf = f"crop=iw/{z:.4f}:ih/{z:.4f}:(iw-iw/{z:.4f})/2:(ih-ih/{z:.4f})/2,scale=iw*{z:.4f}:ih*{z:.4f}"
                    else:
                        vf = None
                    if vf:
                        scmd.extend(["-vf", vf])
                scmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(sliced)])
                sproc = subprocess.run(scmd, capture_output=True, text=True, timeout=180)
                if sproc.returncode != 0 or not sliced.is_file():
                    return {
                        "ok": False,
                        "reason": f"segment_slice_failed:{idx}",
                        "stderr": (sproc.stderr or "")[-2000:],
                    }
                target_clip = sliced

            escaped = str(target_clip).replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        cmd = [
            ffmpeg_bin,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_file),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-af",
            "loudnorm=I=-14:TP=-1.5:LRA=11",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(out_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    return {
        "ok": proc.returncode == 0 and out_path.is_file(),
        "output_path": str(out_path) if out_path.is_file() else None,
        "size_bytes": out_path.stat().st_size if out_path.is_file() else 0,
        "sha256": compute_sha256(out_path) if out_path.is_file() else None,
        "stderr": (proc.stderr or "")[-2000:],
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Cloud Swarm Hub Cinema Media CLI (Cloud Node Only — Never VPS)")
    p.add_argument("--ssh", default=None)
    p.add_argument("--password", default=None)
    p.add_argument("--key", dest="ssh_key", default=None)
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--hub-url", default=None)
    p.add_argument("--token", default=None)

    sub = p.add_subparsers(dest="cmd", required=True)

    pr = sub.add_parser("probe")
    pr.add_argument("--agent", default=None)
    pr.add_argument("--no-report", action="store_true")

    pf = sub.add_parser("push-file")
    pf.add_argument("--project", required=True)
    pf.add_argument("--file", required=True)
    pf.add_argument("--kind", default="video", choices=["video", "image", "audio", "subtitle", "contact_sheet", "render_bundle"])
    pf.add_argument("--asset-id", default=None)
    pf.add_argument("--shot-id", default=None)
    pf.add_argument("--revision-id", default=None)
    pf.add_argument("--take-attempt-id", default=None)
    pf.add_argument("--agent", default=None)
    pf.add_argument("--chunk-bytes", type=int, default=262144)

    pl = sub.add_parser("pull-file")
    pl.add_argument("--asset-id", required=True)
    pl.add_argument("--out", required=True)
    pl.add_argument("--chunk-bytes", type=int, default=524288)

    pre = sub.add_parser("preflight")
    pre.add_argument("--file", required=True)
    pre.add_argument("--out-dir", default="./preflight_out")

    rb = sub.add_parser("run-render-bundle")
    rb.add_argument("--bundle", required=True)
    rb.add_argument("--out-dir", required=True)
    rb.add_argument("--entrypoint", default="render.py")
    rb.add_argument("--timeout", type=int, default=300)

    ew = sub.add_parser("extract-edit-window")
    ew.add_argument("--file", required=True)
    ew.add_argument("--start-sec", type=float, required=True)
    ew.add_argument("--end-sec", type=float, required=True)
    ew.add_argument("--fps", type=int, default=24)
    ew.add_argument("--out-dir", default="./edit_window")

    asm = sub.add_parser("assemble-timeline")
    asm.add_argument("--manifest", required=True)
    asm.add_argument("--out", required=True)

    return p


def _make_client(args: argparse.Namespace) -> SwarmClient:
    return SwarmClient(
        ssh_target=args.ssh,
        ssh_key=args.ssh_key,
        ssh_password=args.password,
        ssh_port=args.port,
        hub_url=args.hub_url,
        token=args.token,
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.cmd

    if cmd == "probe":
        report = probe_local_capabilities()
        if not args.no_report and args.agent:
            client = _make_client(args)
            reported = client.invoke(
                ["node-probe", "--agent", args.agent, "--stdin-json"],
                "POST",
                f"/api/nodes/{urllib.parse.quote(args.agent)}/probe",
                report,
            )
            res: dict[str, Any] = {"probe": report, "node": reported}
        else:
            res = {"probe": report}
    elif cmd == "push-file":
        client = _make_client(args)
        res = push_file_resumable(
            client=client,
            project_id=args.project,
            file_path=Path(args.file),
            kind=args.kind,
            asset_id=args.asset_id,
            shot_id=args.shot_id,
            revision_id=args.revision_id,
            take_attempt_id=args.take_attempt_id,
            agent_id=args.agent,
            chunk_bytes=args.chunk_bytes,
        )
    elif cmd == "pull-file":
        client = _make_client(args)
        res = pull_file_resumable(
            client=client,
            asset_id=args.asset_id,
            out_path=Path(args.out),
            chunk_bytes=args.chunk_bytes,
        )
    elif cmd == "preflight":
        res = preflight_media(Path(args.file), Path(args.out_dir))
    elif cmd == "run-render-bundle":
        res = run_render_bundle(
            Path(args.bundle),
            Path(args.out_dir),
            entrypoint=args.entrypoint,
            timeout=args.timeout,
        )
    elif cmd == "extract-edit-window":
        res = extract_edit_window(
            Path(args.file),
            start_sec=args.start_sec,
            end_sec=args.end_sec,
            fps=args.fps,
            out_dir=Path(args.out_dir),
        )
    elif cmd == "assemble-timeline":
        res = assemble_timeline(Path(args.manifest), Path(args.out))
    else:
        raise ValueError(f"Unsupported command: {cmd}")

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
