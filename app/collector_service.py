import asyncio
import subprocess
import sys
import threading
from dataclasses import dataclass

from .config import BASE_DIR
from .collector import fetch_channels
from .media import download_media_items, scan_media_channel

_lock = threading.Lock()
_watch_proc: subprocess.Popen | None = None
_fetch_task_running = False


@dataclass
class CollectorStatus:
    fetch_running: bool = False
    watch_running: bool = False
    watch_pid: int | None = None
    last_message: str = ""
    progress: dict | None = None


_status = CollectorStatus()
_progress: dict | None = None


def get_status() -> CollectorStatus:
    global _watch_proc
    watch_running = _watch_proc is not None and _watch_proc.poll() is None
    if _watch_proc is not None and not watch_running:
        _watch_proc = None
    return CollectorStatus(
        fetch_running=_fetch_task_running,
        watch_running=watch_running,
        watch_pid=_watch_proc.pid if watch_running and _watch_proc else None,
        last_message=_status.last_message,
        progress=dict(_progress) if _progress else None,
    )


def _set_message(message: str):
    _status.last_message = message


def _set_progress(payload):
    global _progress
    if isinstance(payload, str):
        _set_message(payload)
        return
    message = payload.get("message") or ""
    if message:
        _set_message(message)
    _progress = {
        "filename": payload.get("filename") or "",
        "item_id": payload.get("item_id"),
        "index": payload.get("index") or 0,
        "total": payload.get("total") or 0,
        "received": payload.get("received") or 0,
        "complete": payload.get("complete") or 0,
        "percent": payload.get("percent") or 0,
    }


def _clear_progress():
    global _progress
    _progress = None


def _busy_error() -> dict | None:
    status = get_status()
    if status.fetch_running or status.watch_running:
        return {
            "ok": False,
            "error": status.last_message or "A download is already running. Wait for it to finish.",
        }
    return None


def run_fetch(channel_key: str | None, limit: int) -> dict:
    global _fetch_task_running
    with _lock:
        busy = _busy_error()
        if busy:
            return busy
        _fetch_task_running = True

    try:
        saved = asyncio.run(fetch_channels(limit, channel_key))
        total = sum(saved.values())
        label = channel_key or "all channels"
        _set_message(f"Fetched {total} new posts from {label}.")
        return {"ok": True, "saved": saved, "total": total, "message": _status.last_message}
    except Exception as exc:
        _set_message(str(exc))
        return {"ok": False, "error": str(exc)}
    finally:
        _fetch_task_running = False


def run_media_scan(channel_key: str, limit: int) -> dict:
    global _fetch_task_running
    with _lock:
        busy = _busy_error()
        if busy:
            return busy
        _fetch_task_running = True

    try:
        result = asyncio.run(scan_media_channel(channel_key, limit, on_progress=_set_progress))
        found = result.get("found", 0)
        title = result.get("title") or channel_key
        _set_message(f"Scan complete: {found} media items from {title}.")
        return {"ok": True, **result, "message": _status.last_message}
    except Exception as exc:
        _set_message(str(exc))
        return {"ok": False, "error": str(exc)}
    finally:
        _clear_progress()
        _fetch_task_running = False


def run_media_download(
    channel_key: str | None = None,
    kind: str | None = None,
    item_id: int | None = None,
) -> dict:
    global _fetch_task_running
    with _lock:
        busy = _busy_error()
        if busy:
            return busy
        _fetch_task_running = True

    try:
        result = asyncio.run(
            download_media_items(
                channel_key,
                kind=kind,
                item_id=item_id,
                on_progress=_set_progress,
            )
        )
        _set_message(
            f"Download finished: {result.get('downloaded', 0)} saved, "
            f"{result.get('skipped', 0)} already present, {result.get('errors', 0)} failed."
        )
        return {"ok": True, **result, "message": _status.last_message}
    except Exception as exc:
        _set_message(str(exc))
        return {"ok": False, "error": str(exc)}
    finally:
        _clear_progress()
        _fetch_task_running = False


def start_watch(backfill: int = 50) -> dict:
    global _watch_proc
    with _lock:
        status = get_status()
        if status.fetch_running or status.watch_running:
            return {"ok": False, "error": "Telegram session is already in use."}

        cmd = [
            sys.executable, "-m", "app.collector",
            "--backfill", str(backfill),
            "--watch",
        ]
        _watch_proc = subprocess.Popen(
            cmd,
            cwd=str(BASE_DIR),
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
        )
        _set_message("Watching all channels for new jobs.")
        return {"ok": True, "pid": _watch_proc.pid, "message": _status.last_message}


def stop_watch() -> dict:
    global _watch_proc
    with _lock:
        if _watch_proc is None or _watch_proc.poll() is not None:
            _watch_proc = None
            return {"ok": False, "error": "Watch is not running."}

        _watch_proc.terminate()
        try:
            _watch_proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _watch_proc.kill()
            _watch_proc.wait(timeout=5)
        _watch_proc = None
        _set_message("Stopped watching channels.")
        return {"ok": True, "message": _status.last_message}
