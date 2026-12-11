import json
from dataclasses import dataclass, field
from pathlib import Path

from .config import BASE_DIR, DEFAULT_ROLE_KEYWORDS

CHANNELS_PATH = BASE_DIR / "channels.json"


@dataclass
class ChannelConfig:
    key: str
    name: str
    telegram: str
    target_batch: int = 2026
    min_ctc_lpa: float = 10
    min_stipend_monthly: float = 50000
    default_days: int = 2
    max_days: int = 14
    role_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_ROLE_KEYWORDS))
    telegram_id: str | None = None


def _parse_channel(raw: dict) -> ChannelConfig:
    keywords = raw.get("role_keywords") or DEFAULT_ROLE_KEYWORDS
    return ChannelConfig(
        key=str(raw["key"]).strip(),
        name=str(raw.get("name") or raw["key"]).strip(),
        telegram=str(raw["telegram"]).strip(),
        target_batch=int(raw.get("target_batch", 2026)),
        min_ctc_lpa=float(raw.get("min_ctc_lpa", 10)),
        min_stipend_monthly=float(raw.get("min_stipend_monthly", 50000)),
        default_days=int(raw.get("default_days", 2)),
        max_days=int(raw.get("max_days", 14)),
        role_keywords=[str(x).strip().lower() for x in keywords if str(x).strip()],
        telegram_id=str(raw["telegram_id"]).strip() if raw.get("telegram_id") else None,
    )


def load_channels() -> list[ChannelConfig]:
    if not CHANNELS_PATH.exists():
        return []
    data = json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))
    return [_parse_channel(item) for item in data.get("channels", []) if item.get("key") and item.get("telegram")]


def get_channel(key: str | None) -> ChannelConfig | None:
    if not key:
        return None
    for channel in load_channels():
        if channel.key == key:
            return channel
    return None


def get_default_channel() -> ChannelConfig | None:
    channels = load_channels()
    return channels[0] if channels else None


def get_channel_or_default(key: str | None) -> ChannelConfig | None:
    return get_channel(key) or get_default_channel()


def channel_by_telegram_id(telegram_id: str | int) -> ChannelConfig | None:
    needle = str(telegram_id)
    for channel in load_channels():
        if channel.telegram_id == needle:
            return channel
    return None
