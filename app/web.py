import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .channels import get_channel, get_channel_or_default, load_channels
from .collector_service import get_status, run_fetch, run_media_download, run_media_scan, start_watch, stop_watch
from .config import DOWNLOADS_DIR, STATIC_DIR, TEMPLATES_DIR
from .db import (
    backfill_channel_keys,
    delete_oldest_posts,
    fetch_listings,
    fetch_media_items,
    get_media_item,
    media_stats,
)
from .filters import format_comp, matches_listing, parse_posted_at, relative_time
from .media import get_media_channel_or_default, load_media_channels


@asynccontextmanager
async def lifespan(app: FastAPI):
    default = get_channel_or_default(None)
    if default:
        backfill_channel_keys(default.key)
    yield


app = FastAPI(title="Telegram Job Filter", lifespan=lifespan)
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def enrich_listing(listing: dict) -> dict:
    item = dict(listing)
    item["comp_display"] = format_comp(listing)
    item["posted_relative"] = relative_time(listing.get("posted_at"))
    item["batch_display"] = ", ".join(str(y) for y in listing.get("batch_years") or []) or "Any"
    item["is_remote"] = "remote" in (listing.get("location") or "").lower()
    item["is_intern"] = "intern" in (listing.get("role") or "").lower()
    return item


def is_today(posted_at: str | None) -> bool:
    dt = parse_posted_at(posted_at)
    if dt is None:
        return False
    now = datetime.now(timezone.utc)
    return dt.date() == now.date()


def qbool(values: list[str] | str | None, *, default: bool = True) -> bool:
    if values is None:
        return default
    if isinstance(values, str):
        items = [values]
    else:
        items = values
    if not items:
        return default
    return any(v.lower() in ("1", "true", "yes", "on") for v in items)


def _query_present(request: Request, name: str) -> bool:
    return name in request.query_params


def format_size(n: int | None) -> str:
    if not n:
        return "Unknown size"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def enrich_media_item(item: dict) -> dict:
    data = dict(item)
    data["posted_relative"] = relative_time(item.get("posted_at"))
    data["size_display"] = format_size(item.get("size"))
    caption = (item.get("caption") or "").strip()
    data["caption_preview"] = caption[:180] + ("..." if len(caption) > 180 else "")
    data["is_downloaded"] = item.get("status") == "downloaded" and bool(item.get("local_path"))
    return data


def nav_context(active_channel=None, active_media=None):
    return {
        "channels": load_channels(),
        "media_channels": load_media_channels(),
        "active_channel": active_channel,
        "active_media": active_media,
        "collector_status": get_status(),
    }


@app.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    channel: str = Query(""),
    days: int | None = Query(None),
    batch: int | None = Query(None),
    require_pay: list[str] | None = Query(None),
    require_role: list[str] | None = Query(None),
    require_batch: list[str] | None = Query(None),
    role: str | None = Query(None),
):
    active = get_channel_or_default(channel)
    if active is None:
        return HTMLResponse("<h1>No channels configured</h1><p>Add channels to channels.json</p>", status_code=500)

    use_defaults = not any(
        _query_present(request, key)
        for key in ("days", "batch", "require_pay", "require_role", "require_batch", "role")
    )

    resolved_days = active.default_days if use_defaults or days is None else days
    resolved_days = max(1, min(resolved_days, active.max_days))
    resolved_batch = active.target_batch if use_defaults or batch is None else batch
    resolved_role = "" if use_defaults or role is None else role
    pay_filter = active and True if use_defaults else qbool(require_pay)
    role_filter = active and True if use_defaults else qbool(require_role)
    batch_filter = active and True if use_defaults else qbool(require_batch)

    all_listings = [enrich_listing(item) for item in fetch_listings(channel_key=active.key)]
    role_query = resolved_role.strip().lower()
    keywords = [role_query] if role_query else active.role_keywords

    filtered = []
    for item in all_listings:
        if role_query and role_query not in (item.get("role") or "").lower():
            continue
        if matches_listing(
            item,
            batch_year=resolved_batch,
            role_keywords=keywords,
            days=resolved_days,
            min_ctc_lpa=active.min_ctc_lpa,
            min_stipend_monthly=active.min_stipend_monthly,
            require_batch=batch_filter,
            require_role=role_filter if not role_query else False,
            require_pay=pay_filter,
            require_recency=True,
        ):
            filtered.append(item)

    stats = {
        "total": len(all_listings),
        "matching": len(filtered),
        "today": sum(1 for item in all_listings if is_today(item.get("posted_at"))),
    }

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "listings": filtered,
            "stats": stats,
            **nav_context(active_channel=active, active_media=None),
            "filters": {
                "days": resolved_days,
                "batch": resolved_batch,
                "require_pay": pay_filter,
                "require_role": role_filter,
                "require_batch": batch_filter,
                "role": resolved_role,
            },
            "presets": [2, 7, active.max_days],
            "target_batch": active.target_batch,
            "min_ctc": active.min_ctc_lpa,
            "min_stipend": active.min_stipend_monthly,
        },
    )


@app.post("/api/posts/cleanup")
def api_posts_cleanup(channel: str = Query(""), limit: int = Query(100)):
    active = get_channel(channel.strip() or None)
    if active is None:
        return JSONResponse({"ok": False, "error": "Unknown channel"}, status_code=404)
    deleted = delete_oldest_posts(active.key, max(1, min(limit, 100)))
    return {
        "ok": True,
        "deleted": deleted,
        "message": f"Deleted {deleted} oldest posts from {active.name}.",
    }


@app.post("/api/fetch")
def api_fetch(channel: str = Query(""), limit: int = Query(100)):
    channel_key = channel.strip() or None
    result = run_fetch(channel_key, max(1, min(limit, 500)))
    code = 200 if result.get("ok") else 409
    return JSONResponse(result, status_code=code)


@app.post("/api/watch/start")
def api_watch_start(backfill: int = Query(50)):
    result = start_watch(max(0, min(backfill, 500)))
    code = 200 if result.get("ok") else 409
    return JSONResponse(result, status_code=code)


@app.post("/api/watch/stop")
def api_watch_stop():
    result = stop_watch()
    code = 200 if result.get("ok") else 409
    return JSONResponse(result, status_code=code)


@app.get("/api/status")
def api_status():
    status = get_status()
    return {
        "fetch_running": status.fetch_running,
        "watch_running": status.watch_running,
        "watch_pid": status.watch_pid,
        "message": status.last_message,
        "progress": status.progress,
    }


@app.get("/media", response_class=HTMLResponse)
def media_page(
    request: Request,
    channel: str = Query(""),
    kind: str = Query(""),
):
    active = get_media_channel_or_default(channel.strip() or None)
    if active is None:
        return HTMLResponse(
            "<h1>No media channels configured</h1><p>Add channels to media_channels.json</p>",
            status_code=500,
        )

    kind_filter = kind.strip().lower()
    if kind_filter not in {"", "video", "pdf", "photo", "other"}:
        kind_filter = ""

    items = [
        enrich_media_item(item)
        for item in fetch_media_items(active.key, kind=kind_filter or None)
    ]
    stats = media_stats(active.key)
    stats["matching"] = len(items)

    return templates.TemplateResponse(
        request,
        "media.html",
        {
            **nav_context(active_channel=None, active_media=active),
            "items": items,
            "stats": stats,
            "kind": kind_filter,
            "kinds": [
                ("", "All"),
                ("video", "Videos"),
                ("pdf", "PDFs"),
                ("photo", "Photos"),
                ("other", "Other"),
            ],
            "downloads_dir": str((DOWNLOADS_DIR / active.key).resolve()),
        },
    )


@app.post("/api/media/scan")
def api_media_scan(channel: str = Query(""), limit: int = Query(500)):
    active = get_media_channel_or_default(channel.strip() or None)
    if active is None:
        return JSONResponse({"ok": False, "error": "Unknown media channel"}, status_code=404)
    result = run_media_scan(active.key, max(1, min(limit, 5000)))
    code = 200 if result.get("ok") else 409
    return JSONResponse(result, status_code=code)


@app.post("/api/media/download")
def api_media_download(
    channel: str = Query(""),
    kind: str = Query(""),
    item_id: int | None = Query(None),
):
    kind_filter = kind.strip().lower() or None
    if kind_filter not in {None, "video", "pdf", "photo", "other"}:
        kind_filter = None
    channel_key = channel.strip() or None
    result = run_media_download(channel_key, kind=kind_filter, item_id=item_id)
    code = 200 if result.get("ok") else 409
    return JSONResponse(result, status_code=code)


@app.post("/api/media/open-folder")
def api_media_open_folder(channel: str = Query("")):
    active = get_media_channel_or_default(channel.strip() or None)
    if active is None:
        return JSONResponse({"ok": False, "error": "Unknown media channel"}, status_code=404)
    dest = (DOWNLOADS_DIR / active.key).resolve()
    root = DOWNLOADS_DIR.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    if not dest.is_relative_to(root):
        return JSONResponse({"ok": False, "error": "Invalid folder"}, status_code=400)
    os.startfile(dest)
    return {"ok": True, "path": str(dest)}


@app.get("/api/media/file/{item_id}")
def api_media_file(item_id: int):
    item = get_media_item(item_id)
    if not item or item.get("status") != "downloaded" or not item.get("local_path"):
        return JSONResponse({"ok": False, "error": "File is not downloaded yet"}, status_code=404)
    path = Path(item["local_path"]).resolve()
    root = DOWNLOADS_DIR.resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return JSONResponse({"ok": False, "error": "File is missing on disk"}, status_code=404)
    return FileResponse(
        path,
        filename=item.get("filename") or path.name,
        media_type=item.get("mime_type") or None,
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.web:app", host="127.0.0.1", port=8000, reload=False)
