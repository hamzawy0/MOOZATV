"""
MOOZATV — Resumable Offline Download Manager.
Supports:
  1. Direct HTTP(S) files (MP4/MKV/etc.) with HTTP Range byte-level resume.
  2. HLS (.m3u8) streams with segment-level resume.
  3. Automatic retry on network disconnection.
  4. Persistent state across app/PC restarts (%LOCALAPPDATA%/MOOZATV/downloads.json).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.parse
from pathlib import Path

import urllib3
import requests
from PySide6.QtCore import QObject, Signal

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from app.history import get_app_data_dir


def get_downloads_dir() -> Path:
    """Return ~/Videos/MOOZATV as the default offline storage folder."""
    videos = Path(os.path.expanduser("~")) / "Videos" / "MOOZATV"
    videos.mkdir(parents=True, exist_ok=True)
    return videos


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|\r\n]+', "_", name).strip(" .")
    return cleaned[:100] or "video"


class DownloadManager(QObject):
    """Thread-safe persistent download manager with Range + HLS resume."""

    updated = Signal()  # emitted whenever any download state/progress changes

    STATUS_QUEUED = "queued"
    STATUS_DOWNLOADING = "downloading"
    STATUS_PAUSED = "paused"
    STATUS_COMPLETED = "completed"
    STATUS_ERROR = "error"

    def __init__(self):
        super().__init__()
        self._state_file = get_app_data_dir() / "downloads.json"
        self._lock = threading.Lock()
        self._tasks: dict[str, dict] = {}
        self._stop_flags: dict[str, threading.Event] = {}
        self._active_threads: dict[str, threading.Thread] = {}
        self._last_ui_emit = 0.0

        self._load_state()

    # ── Persistence ───────────────────────────────────────────────────────
    def _load_state(self):
        if self._state_file.exists():
            try:
                with open(self._state_file, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    self._tasks = raw
            except Exception:
                self._tasks = {}

    def _save_state(self):
        try:
            tmp = self._state_file.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._tasks, f, ensure_ascii=False, indent=2)
            tmp.replace(self._state_file)
        except Exception:
            pass

    def _emit_updated(self, force: bool = False):
        now = time.time()
        if force or (now - self._last_ui_emit >= 0.35):
            self._last_ui_emit = now
            self.updated.emit()

    # ── Public API ────────────────────────────────────────────────────────
    def auto_resume_pending(self):
        """Resume any downloads that were active/queued before app/PC closed."""
        with self._lock:
            to_resume = [
                tid for tid, t in self._tasks.items()
                if t.get("status") in (self.STATUS_DOWNLOADING, self.STATUS_QUEUED)
            ]
        for tid in to_resume:
            self.resume_download(tid)

    def start_download(
        self,
        title: str,
        url: str,
        headers: dict | None = None,
        poster: str = "",
        item_id: str = "",
    ) -> str:
        """Queue and start a new download (or resume if same URL already exists)."""
        tid = hashlib.md5(url.encode("utf-8")).hexdigest()[:12]

        with self._lock:
            if tid in self._tasks:
                existing = self._tasks[tid]
                if existing.get("status") == self.STATUS_COMPLETED and Path(existing.get("file_path", "")).exists():
                    return tid
                # Resume existing task
                self._tasks[tid]["status"] = self.STATUS_QUEUED
                self._save_state()
            else:
                dl_dir = get_downloads_dir()
                safe = _sanitize_filename(title)
                is_hls = ".m3u8" in url.lower()
                ext = ".ts" if is_hls else self._guess_ext(url)
                final_path = dl_dir / f"{safe}_{tid}{ext}"
                part_path = dl_dir / f"{safe}_{tid}{ext}.part"

                self._tasks[tid] = {
                    "id": tid,
                    "item_id": item_id,
                    "title": title,
                    "url": url,
                    "headers": headers or {},
                    "poster": poster,
                    "is_hls": is_hls,
                    "file_path": str(final_path),
                    "part_path": str(part_path),
                    "hls_dir": str(dl_dir / f".hls_{tid}"),
                    "hls_total": 0,
                    "hls_done": 0,
                    "downloaded": 0,
                    "total": 0,
                    "speed": 0,
                    "status": self.STATUS_QUEUED,
                    "error": "",
                    "created_at": int(time.time()),
                }
                self._save_state()

        self._emit_updated(force=True)
        self._launch_worker(tid)
        return tid

    def pause_download(self, tid: str):
        with self._lock:
            if tid in self._stop_flags:
                self._stop_flags[tid].set()
            if tid in self._tasks and self._tasks[tid]["status"] in (self.STATUS_DOWNLOADING, self.STATUS_QUEUED):
                self._tasks[tid]["status"] = self.STATUS_PAUSED
                self._tasks[tid]["speed"] = 0
                self._save_state()
        self._emit_updated(force=True)

    def resume_download(self, tid: str):
        with self._lock:
            t = self._tasks.get(tid)
            if not t or t["status"] == self.STATUS_COMPLETED:
                return
            if tid in self._active_threads and self._active_threads[tid].is_alive():
                return
            t["status"] = self.STATUS_QUEUED
            t["error"] = ""
            self._save_state()
        self._emit_updated(force=True)
        self._launch_worker(tid)

    def delete_download(self, tid: str):
        self.pause_download(tid)
        with self._lock:
            t = self._tasks.pop(tid, None)
            self._save_state()
        if t:
            for key in ("file_path", "part_path"):
                p = Path(t.get(key, ""))
                if p.exists():
                    try:
                        p.unlink()
                    except Exception:
                        pass
            hls_dir = Path(t.get("hls_dir", ""))
            if hls_dir.exists():
                shutil.rmtree(hls_dir, ignore_errors=True)
        self._emit_updated(force=True)

    def get_all(self) -> list[dict]:
        with self._lock:
            items = [dict(v) for v in self._tasks.values()]
        items.sort(key=lambda x: x.get("created_at", 0), reverse=True)
        return items

    # ── Worker launcher ───────────────────────────────────────────────────
    def _launch_worker(self, tid: str):
        stop_ev = threading.Event()
        with self._lock:
            self._stop_flags[tid] = stop_ev
            t = threading.Thread(target=self._run_worker, args=(tid, stop_ev), daemon=True)
            self._active_threads[tid] = t
        t.start()

    def _run_worker(self, tid: str, stop_ev: threading.Event):
        with self._lock:
            task = dict(self._tasks.get(tid, {}))
            if not task:
                return
            self._tasks[tid]["status"] = self.STATUS_DOWNLOADING
            self._save_state()
        self._emit_updated(force=True)

        try:
            if task.get("is_hls"):
                self._download_hls(tid, task, stop_ev)
            else:
                self._download_direct(tid, task, stop_ev)
        except Exception as exc:
            if not stop_ev.is_set():
                with self._lock:
                    if tid in self._tasks:
                        self._tasks[tid]["status"] = self.STATUS_ERROR
                        self._tasks[tid]["error"] = str(exc)
                        self._tasks[tid]["speed"] = 0
                        self._save_state()
                self._emit_updated(force=True)

    # ── Direct HTTP Range Resumable Download ──────────────────────────────
    def _download_direct(self, tid: str, task: dict, stop_ev: threading.Event):
        url = task["url"]
        headers = dict(task.get("headers") or {})
        if "User-Agent" not in headers and "user-agent" not in headers:
            headers["User-Agent"] = "Mozilla/5.0"

        part_path = Path(task["part_path"])
        final_path = Path(task["file_path"])
        part_path.parent.mkdir(parents=True, exist_ok=True)

        retries = 0
        max_retries = 30

        while not stop_ev.is_set():
            existing_size = part_path.stat().st_size if part_path.exists() else 0
            req_headers = dict(headers)
            if existing_size > 0:
                req_headers["Range"] = f"bytes={existing_size}-"

            try:
                with requests.get(url, headers=req_headers, stream=True, timeout=25, verify=False) as r:
                    if r.status_code == 416:
                        # Already complete!
                        break
                    r.raise_for_status()

                    if r.status_code == 206:
                        mode = "ab"
                        content_len = int(r.headers.get("Content-Length", 0))
                        total_size = existing_size + content_len if content_len else task.get("total", 0)
                    else:
                        # Server ignored Range; restart from 0
                        mode = "wb"
                        existing_size = 0
                        total_size = int(r.headers.get("Content-Length", 0))

                    with self._lock:
                        if tid in self._tasks:
                            self._tasks[tid]["total"] = total_size
                            self._tasks[tid]["downloaded"] = existing_size
                            self._tasks[tid]["error"] = ""

                    downloaded = existing_size
                    last_time = time.time()
                    last_bytes = downloaded
                    last_save = time.time()

                    with open(part_path, mode) as f:
                        for chunk in r.iter_content(chunk_size=262144):  # 256 KB
                            if stop_ev.is_set():
                                return
                            if not chunk:
                                continue
                            f.write(chunk)
                            downloaded += len(chunk)
                            retries = 0  # reset retries on successful data

                            now = time.time()
                            dt = now - last_time
                            if dt >= 0.5:
                                speed = int((downloaded - last_bytes) / dt)
                                last_time = now
                                last_bytes = downloaded
                                with self._lock:
                                    if tid in self._tasks:
                                        self._tasks[tid]["downloaded"] = downloaded
                                        self._tasks[tid]["speed"] = speed
                                        if now - last_save >= 2.0:
                                            self._save_state()
                                            last_save = now
                                self._emit_updated()

                    # Stream finished cleanly
                    with self._lock:
                        if tid in self._tasks:
                            self._tasks[tid]["downloaded"] = downloaded
                            if total_size == 0:
                                self._tasks[tid]["total"] = downloaded
                    break

            except requests.exceptions.RequestException as exc:
                if stop_ev.is_set():
                    return
                retries += 1
                if retries > max_retries:
                    raise exc
                wait_s = min(15, 2 * retries)
                with self._lock:
                    if tid in self._tasks:
                        self._tasks[tid]["speed"] = 0
                        self._tasks[tid]["error"] = f"Retrying ({retries}/{max_retries})..."
                        self._save_state()
                self._emit_updated(force=True)
                stop_ev.wait(wait_s)

        if stop_ev.is_set():
            return

        # Rename .part -> final file
        if part_path.exists():
            if final_path.exists():
                final_path.unlink()
            part_path.replace(final_path)

        with self._lock:
            if tid in self._tasks:
                self._tasks[tid]["status"] = self.STATUS_COMPLETED
                self._tasks[tid]["speed"] = 0
                self._tasks[tid]["error"] = ""
                self._save_state()
        self._emit_updated(force=True)

    # ── HLS (.m3u8) Segment-Level Resumable Download ──────────────────────
    def _download_hls(self, tid: str, task: dict, stop_ev: threading.Event):
        url = task["url"]
        headers = dict(task.get("headers") or {})
        if "User-Agent" not in headers and "user-agent" not in headers:
            headers["User-Agent"] = "Mozilla/5.0"

        hls_dir = Path(task["hls_dir"])
        hls_dir.mkdir(parents=True, exist_ok=True)
        final_path = Path(task["file_path"])

        # Fetch playlist (resolve master playlist if needed)
        media_url, segments = self._fetch_hls_segments(url, headers)
        if not segments:
            raise RuntimeError("No HLS segments found in playlist.")

        total_segs = len(segments)
        with self._lock:
            if tid in self._tasks:
                self._tasks[tid]["hls_total"] = total_segs
                self._save_state()

        downloaded_bytes = sum(
            p.stat().st_size for p in hls_dir.glob("seg_*.ts") if p.is_file()
        )

        for idx, seg_url in enumerate(segments):
            if stop_ev.is_set():
                return
            seg_file = hls_dir / f"seg_{idx:06d}.ts"
            if seg_file.exists() and seg_file.stat().st_size > 0:
                continue  # already downloaded — resume skips it!

            # Retry loop per segment
            retries = 0
            while not stop_ev.is_set():
                try:
                    t0 = time.time()
                    r = requests.get(seg_url, headers=headers, timeout=20, verify=False)
                    r.raise_for_status()
                    data = r.content
                    tmp_seg = seg_file.with_suffix(".tmp")
                    with open(tmp_seg, "wb") as f:
                        f.write(data)
                    tmp_seg.replace(seg_file)
                    downloaded_bytes += len(data)
                    dt = max(0.05, time.time() - t0)
                    speed = int(len(data) / dt)

                    with self._lock:
                        if tid in self._tasks:
                            self._tasks[tid]["hls_done"] = idx + 1
                            self._tasks[tid]["downloaded"] = downloaded_bytes
                            self._tasks[tid]["speed"] = speed
                            self._tasks[tid]["error"] = ""
                            if idx % 5 == 0:
                                self._save_state()
                    self._emit_updated()
                    break
                except requests.exceptions.RequestException as exc:
                    if stop_ev.is_set():
                        return
                    retries += 1
                    if retries > 15:
                        raise exc
                    with self._lock:
                        if tid in self._tasks:
                            self._tasks[tid]["speed"] = 0
                            self._tasks[tid]["error"] = f"Seg {idx+1} retry ({retries})..."
                    self._emit_updated(force=True)
                    stop_ev.wait(min(10, 2 * retries))

        if stop_ev.is_set():
            return

        # Concatenate segments into final .ts file
        with open(final_path, "wb") as out:
            for idx in range(total_segs):
                seg_file = hls_dir / f"seg_{idx:06d}.ts"
                if seg_file.exists():
                    with open(seg_file, "rb") as inp:
                        shutil.copyfileobj(inp, out)

        shutil.rmtree(hls_dir, ignore_errors=True)

        with self._lock:
            if tid in self._tasks:
                self._tasks[tid]["status"] = self.STATUS_COMPLETED
                self._tasks[tid]["hls_done"] = total_segs
                self._tasks[tid]["total"] = final_path.stat().st_size if final_path.exists() else downloaded_bytes
                self._tasks[tid]["downloaded"] = self._tasks[tid]["total"]
                self._tasks[tid]["speed"] = 0
                self._tasks[tid]["error"] = ""
                self._save_state()
        self._emit_updated(force=True)

    @staticmethod
    def _fetch_hls_segments(url: str, headers: dict) -> tuple[str, list[str]]:
        r = requests.get(url, headers=headers, timeout=20, verify=False)
        r.raise_for_status()
        text = r.text
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

        # Check if master playlist
        if "#EXT-X-STREAM-INF" in text:
            best_url = None
            best_bw = -1
            for i, ln in enumerate(lines):
                if ln.startswith("#EXT-X-STREAM-INF"):
                    m = re.search(r"BANDWIDTH=(\d+)", ln)
                    bw = int(m.group(1)) if m else 0
                    if i + 1 < len(lines) and not lines[i + 1].startswith("#"):
                        cand = urllib.parse.urljoin(url, lines[i + 1])
                        if bw > best_bw:
                            best_bw = bw
                            best_url = cand
            if best_url:
                r2 = requests.get(best_url, headers=headers, timeout=20, verify=False)
                r2.raise_for_status()
                url = best_url
                lines = [ln.strip() for ln in r2.text.splitlines() if ln.strip()]

        segments = [
            urllib.parse.urljoin(url, ln)
            for ln in lines
            if not ln.startswith("#")
        ]
        return url, segments

    @staticmethod
    def _guess_ext(url: str) -> str:
        path = urllib.parse.urlparse(url).path.lower()
        for ext in (".mp4", ".mkv", ".avi", ".mov", ".webm", ".ts", ".m4v"):
            if path.endswith(ext):
                return ext
        return ".mp4"


# Global instance
download_manager = DownloadManager()
