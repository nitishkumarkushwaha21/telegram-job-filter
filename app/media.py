import argparse
import asyncio
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from telethon import TelegramClient
from telethon.tl.types import Message, MessageMediaWebPage

from .collector import resolve_channel
from .config import API_HASH, API_ID, BASE_DIR, DOWNLOADS_DIR, SESSION
from .db import (
    fetch_media_items,
    get_media_item,
    mark_media_downloaded,
    mark_media_error,
    upsert_media_item,
)

MEDIA_CHANNELS_PATH = BASE_DIR / "media_channels.json"
SAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


@dataclass
class MediaChannelConfig:
    key: str
    name: str
    telegram: str
    telegram_id: str | None = None


def load_media_channels() -> list[MediaChannelConfig]:
    if not MEDIA_CHANNELS_PATH.exists():
        return []
    data = json.loads(MEDIA_CHANNELS_PATH.read_text(encoding="utf-8"))
    channels = []
    for item in data.get("channels", []):
        key = str(item.get("key") or "").strip()
        telegram = str(item.get("telegram") or "").strip()
        if not key or not telegram:
            continue
        channels.append(
            MediaChannelConfig(
                key=key,
                name=str(item.get("name") or key).strip(),
                telegram=telegram,
                telegram_id=str(item["telegram_id"]).strip() if item.get("telegram_id") else None,
            )
        )
    return channels


def get_media_channel(key: str | None) -> MediaChannelConfig | None:
    if not key:
        return None
    for channel in load_media_channels():
        if channel.key == key:
            return channel
    return None


def get_media_channel_or_default(key: str | None) -> MediaChannelConfig | None:
    channels = load_media_channels()
    if key:
        for channel in channels:
            if channel.key == key:
                return channel
        return None
    return channels[0] if channels else None


def require_media_config(channel_key: str | None = None) -> MediaChannelConfig:
    if not API_ID or not API_HASH:
        raise ValueError(
            "Missing TELEGRAM_API_ID / TELEGRAM_API_HASH. "
            "Copy .env.example to .env and fill them from https://my.telegram.org/apps"
        )
    channel = get_media_channel_or_default(channel_key)
    if channel is None:
        if channel_key:
            raise ValueError(f"Unknown media channel key: {channel_key}")
        raise ValueError("No media channels configured. Add entries to media_channels.json")
    return channel


def sanitize_filename(name: str) -> str:
    cleaned = SAFE_NAME.sub("_", name).strip(" .")
    return cleaned[:180] or "file"


def classify_media(msg: Message) -> dict | None:
    if not msg.media or isinstance(msg.media, MessageMediaWebPage):
        return None
    if not (msg.photo or msg.document or msg.video or msg.audio or msg.voice or msg.sticker or msg.gif):
        return None

    file = msg.file
    mime = ((file.mime_type if file else "") or "").lower()
    original = (file.name if file else None) or ""
    ext = (file.ext if file else "") or ""
    size = int(file.size) if file and file.size else None

    if msg.video or msg.gif or mime.startswith("video/"):
        kind = "video"
        if not ext:
            ext = ".mp4"
    elif msg.photo or mime.startswith("image/"):
        kind = "photo"
        if not ext:
            ext = ".jpg"
    elif mime == "application/pdf" or original.lower().endswith(".pdf"):
        kind = "pdf"
        if not ext:
            ext = ".pdf"
    else:
        kind = "other"

    if not original:
        original = f"{kind}{ext}"
    original = sanitize_filename(original)
    date_str = msg.date.strftime("%Y-%m-%d") if msg.date else "unknown"
    filename = sanitize_filename(f"{date_str}_{msg.id}_{original}")

    return {
        "message_id": msg.id,
        "kind": kind,
        "filename": filename,
        "mime_type": mime or None,
        "size": size,
        "caption": msg.message or "",
        "posted_at": msg.date.isoformat() if msg.date else None,
    }


def download_dir(channel_key: str) -> Path:
    path = DOWNLOADS_DIR / channel_key
    path.mkdir(parents=True, exist_ok=True)
    return path


def file_is_complete(local_path: str | None, expected_size: int | None = None) -> bool:
    if not local_path:
        return False
    path = Path(local_path)
    if not path.is_file():
        return False
    actual = path.stat().st_size
    if actual <= 0:
        return False
    if expected_size and actual < int(expected_size) * 0.98:
        return False
    return True


async def scan_media_channel(
    channel_key: str,
    limit: int = 500,
    on_progress=None,
) -> dict:
    cfg = require_media_config(channel_key)
    client = TelegramClient(SESSION, API_ID, API_HASH)
    await client.start()
    found = 0
    try:
        entity = await resolve_channel(client, cfg.telegram)
        title = getattr(entity, "title", cfg.telegram)
        if on_progress:
            on_progress(f"Scanning {title} ({limit} messages)...")
        print(f"Scanning media in [{cfg.key}]: {title}")
        async for msg in client.iter_messages(entity, limit=limit):
            item = classify_media(msg)
            if not item:
                continue
            upsert_media_item({
                **item,
                "channel_key": cfg.key,
                "channel_id": str(getattr(entity, "id", "")),
                "status": "indexed",
            })
            found += 1
            if on_progress and found % 25 == 0:
                on_progress(f"Indexed {found} media items from {title}...")
        print(f"  Indexed {found} media items")
        if on_progress:
            on_progress(f"Scan complete: {found} media items from {title}.")
        return {"channel": cfg.key, "title": title, "found": found}
    finally:
        await client.disconnect()


async def download_media_items(
    channel_key: str | None = None,
    kind: str | None = None,
    item_id: int | None = None,
    on_progress=None,
) -> dict:
    if item_id:
        items = [get_media_item(item_id)]
        items = [item for item in items if item]
        if not items:
            raise ValueError(f"Unknown media item: {item_id}")
        channel_key = items[0]["channel_key"]
    else:
        cfg = require_media_config(channel_key)
        channel_key = cfg.key
        items = fetch_media_items(channel_key, kind=kind or None)

    cfg = require_media_config(channel_key)
    dest = download_dir(cfg.key)
    client = TelegramClient(SESSION, API_ID, API_HASH)
    await client.start()
    downloaded = 0
    skipped = 0
    errors = 0
    try:
        entity = await resolve_channel(client, cfg.telegram)
        pending = []
        for item in items:
            filename = item.get("filename") or f"{item['kind']}_{item['message_id']}"
            path = dest / filename
            local = item.get("local_path") or str(path)
            if file_is_complete(local, item.get("size")) or file_is_complete(str(path), item.get("size")):
                if item.get("status") != "downloaded":
                    mark_media_downloaded(item["id"], local if Path(local).is_file() else str(path))
                skipped += 1
                continue
            pending.append((item, path, filename))

        total = len(pending)
        for index, (item, path, filename) in enumerate(pending, start=1):
            if path.is_file() and not file_is_complete(str(path), item.get("size")):
                path.unlink()

            last_update = [0.0]
            item_id_value = item["id"]
            expected = item.get("size") or 0

            def progress(received, complete, *, _index=index, _total=total, _name=filename, _item_id=item_id_value, _expected=expected):
                now = time.time()
                total_bytes = complete or _expected or 0
                if total_bytes and received != total_bytes and now - last_update[0] < 0.25:
                    return
                last_update[0] = now
                percent = round(100 * received / total_bytes, 1) if total_bytes else 0
                if total_bytes:
                    message = (
                        f"Downloading {_index}/{_total}: {_name} "
                        f"({percent:.0f}% · {received / 1_000_000:.0f}/{total_bytes / 1_000_000:.0f} MB)"
                    )
                else:
                    message = f"Downloading {_index}/{_total}: {_name} ({received / 1_000_000:.0f} MB)"
                print(message)
                if on_progress:
                    on_progress({
                        "message": message,
                        "filename": _name,
                        "item_id": _item_id,
                        "index": _index,
                        "total": _total,
                        "received": received,
                        "complete": total_bytes,
                        "percent": min(percent, 100),
                    })

            if on_progress:
                on_progress({
                    "message": f"Downloading {index}/{total}: {filename}",
                    "filename": filename,
                    "item_id": item_id_value,
                    "index": index,
                    "total": total,
                    "received": 0,
                    "complete": expected,
                    "percent": 0,
                })
            print(f"Downloading {index}/{total}: {filename}")
            try:
                msg = await client.get_messages(entity, ids=item["message_id"])
                if msg is None:
                    raise RuntimeError("Message no longer available")
                saved = await client.download_media(
                    msg,
                    file=str(path),
                    progress_callback=progress,
                )
                if not saved or not file_is_complete(str(saved), item.get("size")):
                    raise RuntimeError(
                        "Telegram blocked this download or the file was incomplete. "
                        "The channel may have protected content."
                    )
                mark_media_downloaded(item["id"], str(Path(saved)))
                downloaded += 1
            except Exception as exc:
                errors += 1
                mark_media_error(item["id"], str(exc))
                print(f"  Failed {filename}: {exc}")
                if on_progress:
                    on_progress(f"Failed {filename}: {exc}")
        summary = (
            f"Download finished: {downloaded} saved, {skipped} already present, {errors} failed."
        )
        print(summary)
        if on_progress:
            on_progress(summary)
        return {
            "channel": cfg.key,
            "downloaded": downloaded,
            "skipped": skipped,
            "errors": errors,
            "total": total,
        }
    finally:
        await client.disconnect()


async def main(scan: int, download: bool, channel_key: str | None, kind: str | None, item_id: int | None):
    if scan:
        await scan_media_channel(channel_key or "namaste_ai", scan)
    if download:
        await download_media_items(channel_key, kind=kind, item_id=item_id)
    if not scan and not download:
        raise SystemExit("Pass --scan 500 and/or --download")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Scan and download media from Telegram channels")
    parser.add_argument("--scan", type=int, default=0, metavar="N",
                        help="Index media from the last N messages (e.g. 500)")
    parser.add_argument("--download", action="store_true",
                        help="Download indexed files that are not already on disk")
    parser.add_argument("--channel", default="namaste_ai",
                        help="Media channel key from media_channels.json")
    parser.add_argument("--kind", default="",
                        help="Optional filter: video, pdf, photo, or other")
    parser.add_argument("--id", type=int, default=0,
                        help="Download a single media item by database id")
    args = parser.parse_args()
    channel_key = args.channel.strip() or None
    kind = args.kind.strip() or None
    item_id = args.id or None
    try:
        asyncio.run(main(args.scan, args.download, channel_key, kind, item_id))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
