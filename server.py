#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Drum Sheet Organizer local backend: convert Bilibili links into local MP4 files for frame capture and PDF export.

Listens on 127.0.0.1 only; videos and cookies stay in local folders and are never uploaded to third-party services.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if getattr(sys, "frozen", False):
    # When frozen as an executable: read/write data next to the exe, resources in the unpacked bundle directory
    ROOT = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", ROOT))
else:
    ROOT = Path(__file__).resolve().parent
    RESOURCE_DIR = ROOT
VENDOR = RESOURCE_DIR / "vendor"
if VENDOR.is_dir():
    sys.path.insert(0, str(VENDOR))

DOWNLOAD_DIR = ROOT / "downloads"
DATA_DIR = ROOT / "data"
COOKIE_FILE = DATA_DIR / "cookies.txt"
META_FILE = DATA_DIR / "meta.json"
PORT_FILE = DATA_DIR / "server.json"
SIMPLE_FILE = RESOURCE_DIR / "drum-sheet-organizer.html"
BASE_PORT = 18765
MAX_PORT_TRIES = 12
HOST = "127.0.0.1"
MAX_BODY = 256 * 1024
MIN_CACHE_BYTES = 20 * 1024      # Cache files smaller than this are treated as incomplete downloads and are not reused

ALLOWED_HOSTS = {"bilibili.com", "www.bilibili.com", "m.bilibili.com", "b23.tv", "www.b23.tv",
                 "bili2233.cn", "www.bili2233.cn"}
SHORT_LINK_HOSTS = {"b23.tv", "www.b23.tv", "bili2233.cn", "www.bili2233.cn"}
QUALITY_HEIGHT = {"1080p": 1080, "720p": 720, "480p": 480, "best": None}

_BV_RE = re.compile(r"BV[0-9A-Za-z]{10}", re.IGNORECASE)
_AV_RE = re.compile(r"(?:^|[^0-9A-Za-z])av(\d{1,12})(?![0-9])", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s<>\"'“”‘’，。、；;）)】\]]+", re.IGNORECASE)
_BARE_HOST_RE = re.compile(r"(?:https?://)?(?:(?:www|m)\.)?(?:bilibili\.com/video/(?:BV[0-9A-Za-z]{10}|av\d+)|(?:b23\.tv|bili2233\.cn)/[0-9A-Za-z]+)[^\s<>\"'“”‘’，。、；;）)】\]]*", re.IGNORECASE)

# Common yt-dlp / network errors -> clear user-facing messages
ERROR_HINTS = [
    (r"paid|premium|members?[- ]only|vip|watched only", "This video requires a premium / members-only / paid membership and cannot be downloaded directly. Import your Cookie in the full edition or use a public video."),
    (r"login|sign in|not logged|account|credential|sessdata", "This video requires login. Import your Cookie in the Bilibili dialog of the full edition, or use a public video."),
    (r"412|precondition failed|risk|blocked|forbidden|403", "Bilibili temporarily blocked the request (412/403). Try again later; if it still fails, import Cookie in the full edition."),
    (r"timed out|timeout", "Timed out while accessing Bilibili. Check your network and try again."),
    (r"unsupported url|invalid url|unable to extract|no video|not a valid", "Could not resolve a Bilibili video from this link. Check the URL or shared text and try again."),
    (r"private|deleted|404|not found|removed|unavailable", "This video does not exist, was deleted, or is not visible."),
    (r"format.*not available|requested format|no video formats", "No playable video stream was found. Try again or use another video."),
    (r"unable to download webpage|getaddrinfo|name or service|connection|network|ssl|proxy", "Cannot reach Bilibili (network error). Check your network or proxy and try again."),
]


def friendly_error(msg: str) -> str:
    """Compress a raw error into one actionable message; the original detail stays in the server log."""
    raw = re.sub(r"\x1b\[[0-9;]*m", "", str(msg or "")).strip()
    low = raw.lower()
    for pattern, hint in ERROR_HINTS:
        if re.search(pattern, low):
            return hint
    one = re.sub(r"^ERROR:\s*", "", raw)
    one = re.sub(r"^\[[^\]]+\]\s*[^:：]*[:：]\s*", "", one).strip()
    return ("Video conversion failed: " + one)[:160] if one else "Video conversion failed. Please try again later."

try:
    import yt_dlp
    YTDLP_VERSION = getattr(getattr(yt_dlp, "version", None), "__version__", "unknown")
except Exception as exc:  # pragma: no cover - print a clear message when dependencies are missing
    yt_dlp = None
    YTDLP_VERSION = None
    print("[WARN] yt-dlp is not installed: %s" % exc, flush=True)

try:
    import imageio_ffmpeg
    BUNDLED_FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    BUNDLED_FFMPEG = None


class DownloadCancelled(Exception):
    pass


JOBS: dict[str, dict] = {}
CANCEL_FLAGS: dict[str, threading.Event] = {}
LOCK = threading.Lock()


def find_ffmpeg() -> str | None:
    candidates = [
        os.environ.get("FFMPEG_BINARY"),
        VENDOR / "bin" / "ffmpeg.exe",
        shutil.which("ffmpeg"),
        BUNDLED_FFMPEG,
        Path("C:/ffmpeg/bin/ffmpeg.exe"),
        Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
        Path.home() / "scoop" / "shims" / "ffmpeg.exe",
    ]
    for item in candidates:
        if item and Path(item).is_file():
            return str(Path(item))
    return None


def normalize_bili_url(raw: str) -> str:
    """Accept full links, short links, BV/av IDs, and share text containing a title; return a normalized URL."""
    text = (raw or "").replace("\u200b", "").replace("\ufeff", "").replace("\u3000", " ").strip()
    if not text:
        raise ValueError("Please enter a Bilibili video link or BV ID")

    candidates = [m.group(0).rstrip(".,;!?") for m in _URL_RE.finditer(text)]
    if not candidates:
        m2 = _BARE_HOST_RE.search(text)
        if m2:
            bare = m2.group(0).rstrip(".,;!?")
            candidates = [bare if re.match(r"^https?://", bare, re.IGNORECASE) else "https://" + bare]
    if candidates:
        for url in candidates:
            host = (urllib.parse.urlparse(url).hostname or "").lower()
            if host in ALLOWED_HOSTS or host.endswith(".bilibili.com"):
                return url
        raise ValueError("Only bilibili.com / b23.tv video links are supported")

    # No URL: look for a BV ID / av ID in the text (BV IDs are case-sensitive; normalize the prefix only)
    m = _BV_RE.search(text)
    if m:
        bv = m.group(0)
        return "https://www.bilibili.com/video/BV" + bv[2:]
    m = _AV_RE.search(text)
    if m:
        return "https://www.bilibili.com/video/av" + m.group(1)
    raise ValueError("No Bilibili video link or BV ID found. Paste a video URL, short link, or share text containing a BV ID.")


def expand_short_url(url: str) -> str:
    """Follow b23.tv / bili2233.cn short links to get a canonical URL containing the BV ID, so local cache can match."""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host not in SHORT_LINK_HOSTS:
        return url
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
        })
        with urllib.request.urlopen(req, timeout=8) as resp:
            final = resp.geturl()
        if final and re.search(r"bilibili\.com/video/(BV[0-9A-Za-z]{10}|av\d+)", final, re.IGNORECASE):
            return final
    except Exception:
        pass
    return url


def _prune_jobs() -> None:
    now = time.time()
    with LOCK:
        for jid in [k for k, v in JOBS.items() if now - v.get("updated", 0) > 1800]:
            JOBS.pop(jid, None)
            CANCEL_FLAGS.pop(jid, None)


def _job_update(jid: str, **fields) -> None:
    with LOCK:
        job = JOBS.setdefault(jid, {"job_id": jid, "state": "queued", "updated": time.time()})
        job.update(fields)
        job["updated"] = time.time()


class QuietLogger:
    def __init__(self, jid: str):
        self.jid = jid

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        _job_update(self.jid, message=str(msg)[:240])

    def error(self, msg):
        _job_update(self.jid, message=str(msg)[:240])


def make_cookiefile(content: str) -> None:
    text = (content or "").strip()
    if not text:
        raise ValueError("Cookie content is empty")
    if "# Netscape HTTP Cookie File" in text or (text.splitlines() and "\t" in text.splitlines()[0]):
        lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        if not any(len(ln.split("\t")) >= 7 for ln in lines):
            raise ValueError("Invalid cookies.txt format")
        payload = "# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n"
    else:
        pairs = []
        for part in text.split(";"):
            if "=" not in part:
                continue
            k, v = part.strip().split("=", 1)
            k = k.strip()
            if k and re.fullmatch(r"[A-Za-z0-9_\-]+", k):
                pairs.append((k, v.strip()))
        if not pairs:
            raise ValueError("Unrecognized Cookie format. Paste a cookies.txt file or a string like SESSDATA=xxx; bili_jct=yyy")
        expire = str(int(time.time()) + 365 * 24 * 3600)
        payload = "# Netscape HTTP Cookie File\n" + "".join(
            ".bilibili.com\tTRUE\t/\tFALSE\t%s\t%s\t%s\n" % (expire, k, v) for k, v in pairs
        )
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    COOKIE_FILE.write_text(payload, encoding="utf-8")
    try:
        os.chmod(COOKIE_FILE, 0o600)
    except OSError:
        pass


def load_meta() -> dict:
    try:
        data = json.loads(META_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_meta(meta: dict) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def remember_video(video_id: str, info: dict) -> None:
    if not video_id:
        return
    with LOCK:
        meta = load_meta()
        meta[video_id] = info
        save_meta(meta)


def video_key(url: str) -> str:
    """Deduplication key for a video (BV / av ID), used to reuse in-progress download jobs."""
    text = url or ""
    m = re.search(r"BV[0-9A-Za-z]{10}", text, re.IGNORECASE)
    if m:
        return "BV" + m.group(0)[2:]
    m = re.search(r"(?:/video/|^)(av\d+)", text, re.IGNORECASE)
    if m:
        return m.group(1).lower()
    return text.strip()


def find_cached_download(url: str) -> dict | None:
    """Reuse the local file if this Bilibili video has already been downloaded."""
    m = re.search(r"BV[0-9A-Za-z]{10}", url or "", re.IGNORECASE)
    if not m:
        return None
    video_id = m.group(0)
    if not DOWNLOAD_DIR.is_dir():
        return None
    candidates = []
    for p in DOWNLOAD_DIR.glob(video_id + "_*.*"):
        if p.suffix.lower() not in {".mp4", ".m4v", ".webm"}:
            continue
        try:
            if p.stat().st_size < MIN_CACHE_BYTES:      # Half-downloaded or corrupt small files are not reused
                continue
        except OSError:
            continue
        candidates.append(p)
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    target = candidates[0]
    meta = load_meta().get(video_id, {})
    title = meta.get("title") or re.sub(r"_\d+x\d+$", "", target.stem)
    return {
        "name": target.name,
        "title": title,
        "duration": meta.get("duration"),
        "size": target.stat().st_size,
        "url": "/media/" + urllib.parse.quote(target.name),
    }


def list_downloads() -> list[dict]:
    if not DOWNLOAD_DIR.is_dir():
        return []
    items = []
    for p in DOWNLOAD_DIR.iterdir():
        if not p.is_file() or p.suffix.lower() not in {".mp4", ".m4v", ".webm"}:
            continue
        st = p.stat()
        items.append({
            "name": p.name,
            "title": p.stem,
            "size": st.st_size,
            "mtime": int(st.st_mtime),
            "url": "/media/" + urllib.parse.quote(p.name),
        })
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def make_format(quality: str, has_ffmpeg: bool) -> str:
    height = QUALITY_HEIGHT.get(quality)
    if has_ffmpeg:
        return ("bv*[height<=%d]+ba/b[height<=%d]/bv*/b" % (height, height)) if height else "bv*+ba/b"
    # Without ffmpeg, pick a single stream (progressive MP4 with audio or video-only); frame capture does not need audio
    return ("best[height<=%d][ext=mp4]/bv*[height<=%d]/b[height<=%d]" % (height, height, height)) if height else "best[ext=mp4]/bv*/b"


def do_download(jid: str, url: str, quality: str) -> None:
    cancel_flag = CANCEL_FLAGS.get(jid)
    ffmpeg = find_ffmpeg()
    ydl_opts = {
        "quiet": True,
        "no_warnings": False,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 3,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 4,
        "paths": {"home": str(DOWNLOAD_DIR)},
        "outtmpl": {"default": "%(id)s_%(width)sx%(height)s.%(ext)s"},
        "merge_output_format": "mp4",
        "overwrites": True,
        "format": make_format(quality, bool(ffmpeg)),
        "format_sort": ["ext:mp4", "vcodec:avc1", "res", "fps"],
        "logger": QuietLogger(jid),
    }
    if ffmpeg:
        # The bundled ffmpeg binary is not named ffmpeg.exe; pass the full path (a directory makes yt-dlp miss it)
        ydl_opts["ffmpeg_location"] = str(ffmpeg)
    if COOKIE_FILE.is_file():
        ydl_opts["cookiefile"] = str(COOKIE_FILE)

    def progress_hook(d):
        if cancel_flag and cancel_flag.is_set():
            raise DownloadCancelled()
        status = d.get("status")
        if status == "downloading":
            done = d.get("downloaded_bytes") or 0
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            pct = round(done / total * 100, 1) if total else None
            _job_update(
                jid,
                state="downloading",
                percent=pct,
                downloaded=done,
                total=total,
                speed=d.get("speed"),
                eta=d.get("eta"),
                stage="Merging MP4" if d.get("postprocessor") else "Downloading video stream",
                message="",
            )
        elif status == "finished":
            _job_update(jid, state="processing", percent=99, stage="Merging MP4", message="")

    ydl_opts["progress_hooks"] = [progress_hook]

    try:
        if yt_dlp is None:
            raise RuntimeError("Missing yt-dlp dependency. Run start.bat to install dependencies.")
        _job_update(jid, state="downloading", percent=0, stage="Resolving video info", message="")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if cancel_flag and cancel_flag.is_set():
                raise DownloadCancelled()
            video_id = str((info or {}).get("id") or "video")
            candidates = sorted(
                [p for p in DOWNLOAD_DIR.glob(video_id + "_*.*") if p.suffix.lower() in {".mp4", ".m4v", ".m4s", ".webm"}],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if not candidates:
                final_path = ydl.prepare_filename(info)
                if final_path.exists():
                    candidates = [Path(final_path)]
            if not candidates:
                raise RuntimeError("Download completed but no video file was found")
            target = candidates[0]
            note = ""
            if target.suffix.lower() == ".m4s":
                converted = target.with_suffix(".mp4")
                if ffmpeg:
                    import subprocess
                    subprocess.run(
                        [ffmpeg, "-y", "-i", str(target), "-c", "copy", str(converted)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
                    )
                else:
                    # Bilibili m4s is an ISO BMFF video stream; browsers can play it as MP4 (silent, fine for frame capture)
                    target.replace(converted)
                    note = "Silent single-stream mode (fine for frame capture)"
                target = converted
            elif target.suffix.lower() != ".mp4" and ffmpeg:
                converted = target.with_suffix(".mp4")
                import subprocess
                subprocess.run(
                    [ffmpeg, "-y", "-i", str(target), "-c", "copy", str(converted)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
                )
                target = converted
            if not ffmpeg and not note:
                note = "Silent single-stream mode (fine for frame capture)"

            title = (info or {}).get("title") or target.stem
            result = {
                "name": target.name,
                "title": title,
                "duration": (info or {}).get("duration"),
                "size": target.stat().st_size,
                "url": "/media/" + urllib.parse.quote(target.name),
            }
            remember_video(str((info or {}).get("id") or ""), {
                "title": title,
                "duration": (info or {}).get("duration"),
                "name": target.name,
                "updated": int(time.time()),
            })
            _job_update(
                jid,
                state="done",
                percent=100,
                stage="Conversion complete",
                message=note,
                result=result,
            )
    except DownloadCancelled:
        _job_update(jid, state="cancelled", stage="Cancelled", message="Download cancelled")
    except Exception as exc:
        raw = str(exc).strip() or exc.__class__.__name__
        print("[ERROR] %s" % traceback.format_exc(), flush=True)
        msg = friendly_error(raw)
        _job_update(jid, state="error", stage="Conversion failed", message=msg[:500], raw_error=raw[:500])


class Handler(BaseHTTPRequestHandler):
    server_version = "DrumTabStudio/1.0"

    def log_message(self, fmt, *args):
        if os.environ.get("DRUMTAB_VERBOSE") == "1":
            sys.stderr.write("[HTTP] " + (fmt % args) + "\n")

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")

    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, text):
        self._json({"ok": False, "error": text}, status)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0 or length > MAX_BODY:
            raise ValueError("Request body is empty or too large")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("A JSON object is required")
        return data

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if path in ("/", "/drum-sheet-organizer.html", "/index.html"):
                return self._serve_html(SIMPLE_FILE)
            if path == "/api/health":
                return self._json({
                    "ok": True,
                    "port": self.server.server_address[1],
                    "ytdlp": YTDLP_VERSION,
                    "ffmpeg": bool(find_ffmpeg()),
                    "cookies": COOKIE_FILE.is_file(),
                    "downloads": len(list_downloads()),
                })
            if path == "/api/files":
                return self._json({"ok": True, "files": list_downloads()})
            if path == "/api/cookies":
                return self._json({"ok": True, "has_cookies": COOKIE_FILE.is_file()})
            if path == "/api/progress":
                _prune_jobs()
                jid = (query.get("id") or [""])[0]
                with LOCK:
                    job = dict(JOBS.get(jid, {}))
                if not job:
                    return self._error(404, "Job not found or expired")
                return self._json({"ok": True, "job": job})
            if path.startswith("/media/"):
                return self._serve_media(path[len("/media/"):])
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            return self._error(404, "Resource not found")
        except Exception as exc:
            return self._error(500, str(exc))

    def do_POST(self):
        path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
        try:
            data = self._read_json()
            if path == "/api/resolve":
                url = expand_short_url(normalize_bili_url(data.get("url", "")))
                if yt_dlp is None:
                    return self._error(503, "Missing yt-dlp dependency")
                opts = {"quiet": True, "skip_download": True, "noplaylist": True, "socket_timeout": 20}
                if COOKIE_FILE.is_file():
                    opts["cookiefile"] = str(COOKIE_FILE)
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                return self._json({
                    "ok": True,
                    "id": info.get("id"),
                    "title": info.get("title"),
                    "duration": info.get("duration"),
                    "uploader": info.get("uploader"),
                })
            if path == "/api/fetch":
                url = expand_short_url(normalize_bili_url(data.get("url", "")))
                quality = str(data.get("quality") or "1080p")
                force = bool(data.get("force"))
                if quality not in QUALITY_HEIGHT:
                    raise ValueError("Unsupported quality")
                if yt_dlp is None:
                    return self._error(503, "Missing yt-dlp dependency. Run start.bat to install dependencies.")
                DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
                key = video_key(url)
                # Same video is already downloading/merging: reuse the job so two threads do not write the same output file
                reused_id = None
                with LOCK:
                    for old_id, old_job in JOBS.items():
                        if (old_job.get("video_key") == key and old_job.get("quality") == quality
                                and old_job.get("state") in ("queued", "downloading", "processing")
                                and not (CANCEL_FLAGS.get(old_id) and CANCEL_FLAGS[old_id].is_set())):
                            reused_id = old_id
                            break
                if reused_id:
                    return self._json({"ok": True, "job_id": reused_id, "reused": True}, 202)
                jid = uuid.uuid4().hex[:12]
                cached = None if force else find_cached_download(url)
                if cached:
                    with LOCK:
                        JOBS[jid] = {
                            "job_id": jid, "state": "done", "percent": 100, "stage": "Reusing downloaded video",
                            "message": "Reusing cached local video", "result": cached, "updated": time.time(),
                        }
                    return self._json({"ok": True, "job_id": jid, "cached": True}, 202)
                with LOCK:
                    JOBS[jid] = {"job_id": jid, "state": "queued", "percent": 0, "stage": "Preparing download",
                                 "video_key": key, "quality": quality, "force": force, "updated": time.time()}
                    CANCEL_FLAGS[jid] = threading.Event()
                threading.Thread(target=do_download, args=(jid, url, quality), daemon=True).start()
                return self._json({"ok": True, "job_id": jid, "force": force}, 202)
            if path == "/api/cancel":
                jid = str(data.get("job_id") or "")
                with LOCK:
                    flag = CANCEL_FLAGS.get(jid)
                    if flag:
                        flag.set()
                return self._json({"ok": True})
            if path == "/api/cookies":
                make_cookiefile(data.get("content", ""))
                return self._json({"ok": True, "has_cookies": True})
            return self._error(404, "Endpoint not found")
        except ValueError as exc:
            return self._error(400, str(exc))
        except Exception as exc:
            print("[ERROR] %s" % traceback.format_exc(), flush=True)
            return self._error(500, str(exc)[:500])

    def do_DELETE(self):
        path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
        if path == "/api/cookies":
            try:
                COOKIE_FILE.unlink(missing_ok=True)
                return self._json({"ok": True, "has_cookies": False})
            except Exception as exc:
                return self._error(500, str(exc))
        return self._error(404, "Endpoint not found")

    def _serve_html(self, target: Path):
        if not target.is_file():
            return self._error(404, "Page file not found: " + target.name)
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.end_headers()
        self.wfile.write(body)

    def _serve_media(self, filename):
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            return self._error(400, "Invalid filename")
        target = (DOWNLOAD_DIR / filename).resolve()
        if DOWNLOAD_DIR.resolve() not in target.parents and target != DOWNLOAD_DIR.resolve():
            return self._error(403, "Forbidden")
        if not target.is_file():
            return self._error(404, "Video file not found")
        size = target.stat().st_size
        ctype = mimetypes.guess_type(target.name)[0] or "video/mp4"
        range_header = self.headers.get("Range")
        start, end = 0, size - 1
        status = 200
        if range_header:
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
            if m:
                s, e = m.group(1), m.group(2)
                if s:
                    start = int(s)
                    end = int(e) if e else size - 1
                elif e:
                    start = max(0, size - int(e))
                else:
                    start, end = 0, size - 1
                start = min(start, size - 1)
                end = min(end, size - 1)
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.end_headers()
                    return
                status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Cache-Control", "no-cache")
        self._cors()
        self.end_headers()
        with target.open("rb") as fp:
            fp.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fp.read(min(256 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)


def running_instance_url() -> str | None:
    """Check whether this project already runs locally to avoid duplicate instances."""
    try:
        info = json.loads(PORT_FILE.read_text(encoding="utf-8"))
        port = int(info.get("port") or 0)
        if port <= 0:
            return None
        with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return "http://127.0.0.1:%d/" % port if data.get("ok") else None
    except Exception:
        return None


def open_browser(url: str) -> None:
    if os.environ.get("DRUMTAB_NO_BROWSER") == "1":
        return
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def main():
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    existing = running_instance_url()
    if existing:
        print("Drum Sheet Organizer is already running. Opening: %s" % existing, flush=True)
        open_browser(existing)
        return
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    port = None
    for candidate in range(BASE_PORT, BASE_PORT + MAX_PORT_TRIES):
        try:
            httpd = ThreadingHTTPServer((HOST, candidate), Handler)
            port = candidate
            break
        except OSError:
            continue
    if port is None:
        print("Ports %d-%d are all in use; cannot start" % (BASE_PORT, BASE_PORT + MAX_PORT_TRIES - 1))
        sys.exit(1)
    PORT_FILE.write_text(json.dumps({"port": port, "pid": os.getpid()}), encoding="utf-8")
    url = "http://%s:%d/" % (HOST, port)
    print("=" * 58)
    print(" Drum Sheet Organizer local server started: %s" % url)
    print(" yt-dlp: %s | ffmpeg: %s" % (YTDLP_VERSION or "not installed", find_ffmpeg() or "not installed"))
    print(" Download dir: %s" % DOWNLOAD_DIR)
    print(" Close this window to stop the server; videos stay on this machine only.")
    print("=" * 58, flush=True)
    if os.environ.get("DRUMTAB_NO_BROWSER") != "1":
        threading.Timer(0.8, lambda: open_browser(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        PORT_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
