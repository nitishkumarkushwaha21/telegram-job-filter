import argparse
import asyncio
import json
from datetime import datetime, timezone

from telethon import TelegramClient, events
from telethon.tl.types import Message

from .channels import load_channels
from .config import API_ID, API_HASH, SESSION, CHANNEL
from .db import insert_post, replace_listings_for_post
from .listing_parser import parse_post_listings
from .parser import parse_job


def require_config():
    if not API_ID or not API_HASH:
        raise SystemExit(
            "Missing TELEGRAM_API_ID / TELEGRAM_API_HASH. "
            "Copy .env.example to .env and fill them from https://my.telegram.org/apps"
        )
    channels = load_channels()
    if not channels and not CHANNEL:
        raise SystemExit(
            "No channels configured. Add entries to channels.json or set TELEGRAM_CHANNEL in .env"
        )
    return channels


async def resolve_channel(client: TelegramClient, target: str):
    """Resolve @username, numeric ID, or private group title from dialogs."""
    try:
        return await client.get_entity(target)
    except (ValueError, TypeError):
        pass

    needle = target.strip().lower()
    matches = []
    async for dialog in client.iter_dialogs():
        name = (dialog.name or "").strip()
        if name.lower() == needle:
            matches.append(dialog.entity)

    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        titles = ", ".join(getattr(e, "title", "?") for e in matches)
        raise SystemExit(
            f"Multiple chats match {target!r}: {titles}. "
            "Use a numeric chat ID in channels.json instead."
        )
    raise SystemExit(
        f"Could not find chat {target!r}. "
        "Use @username, numeric ID, or an exact group title from your Telegram chats."
    )


def serialize_message(msg: Message):
    return {
        "id": msg.id,
        "date": msg.date.isoformat() if msg.date else None,
        "sender_id": getattr(msg, "sender_id", None),
        "views": getattr(msg, "views", None),
        "forwards": getattr(msg, "forwards", None),
        "grouped_id": getattr(msg, "grouped_id", None),
        "post_author": getattr(msg, "post_author", None),
    }


async def save_message(channel, msg: Message, channel_key: str):
    text = msg.message or ""
    if not text.strip() and not msg.media:
        return False

    parsed = parse_job(text)
    data = {
        "channel_id": str(getattr(channel, "id", "")),
        "channel_key": channel_key,
        "message_id": msg.id,
        "posted_at": msg.date.isoformat() if msg.date else None,
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "text": text,
        "raw_json": json.dumps(serialize_message(msg), ensure_ascii=False),
        "has_media": bool(msg.media),
        "media_type": type(msg.media).__name__ if msg.media else None,
        **parsed,
    }
    post_id = insert_post(data)
    if post_id is None:
        return False

    listings = parse_post_listings(
        text,
        posted_at=data.get("posted_at"),
        message_id=msg.id,
    )
    replace_listings_for_post(post_id, listings)
    return True


async def collect_channel(client: TelegramClient, channel_cfg, backfill: int):
    channel = await resolve_channel(client, channel_cfg.telegram)
    title = getattr(channel, "title", channel_cfg.telegram)
    print(f"Reading [{channel_cfg.key}]: {title}")

    count = 0
    if backfill > 0:
        async for msg in client.iter_messages(channel, limit=backfill):
            if await save_message(channel, msg, channel_cfg.key):
                count += 1
        print(f"  Backfill saved: {count}")
    return channel, count


async def fetch_channels(backfill: int, channel_key: str | None = None) -> dict[str, int]:
    channels = require_config()
    if channel_key:
        channels = [ch for ch in channels if ch.key == channel_key]
        if not channels:
            raise ValueError(f"Unknown channel key: {channel_key}")

    client = TelegramClient(SESSION, API_ID, API_HASH)
    await client.start()
    saved: dict[str, int] = {}
    try:
        for channel_cfg in channels:
            _, count = await collect_channel(client, channel_cfg, backfill)
            saved[channel_cfg.key] = count
    finally:
        await client.disconnect()
    return saved


async def main(backfill: int, watch: bool, channel_key: str | None = None):
    channels = require_config()
    if channel_key:
        channels = [ch for ch in channels if ch.key == channel_key]
        if not channels:
            raise SystemExit(f"Unknown channel key: {channel_key!r}")
    if not channels:
        from .channels import ChannelConfig
        channels = [ChannelConfig(key="default", name=CHANNEL, telegram=CHANNEL)]

    client = TelegramClient(SESSION, API_ID, API_HASH)
    await client.start()

    resolved = []
    for channel_cfg in channels:
        entity, _ = await collect_channel(client, channel_cfg, backfill)
        resolved.append((channel_cfg, entity))

    if watch:
        entity_map = {entity.id: cfg for cfg, entity in resolved}

        @client.on(events.NewMessage(chats=[entity for _, entity in resolved]))
        async def handler(event):
            cfg = entity_map.get(event.chat_id)
            if cfg and await save_message(event.chat, event.message, cfg.key):
                print(f"[{cfg.key}] Saved new message #{event.message.id}")

        names = ", ".join(cfg.name for cfg, _ in resolved)
        print(f"Watching: {names}. Press Ctrl+C to stop.")
        await client.run_until_disconnected()
    else:
        await client.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill", type=int, default=0,
                        help="Number of recent channel messages to collect")
    parser.add_argument("--watch", action="store_true",
                        help="Keep running and collect new messages")
    parser.add_argument("--channel", default="",
                        help="Only collect from this channel key (see channels.json)")
    args = parser.parse_args()
    channel_key = args.channel.strip() or None
    asyncio.run(main(args.backfill, args.watch, channel_key))
