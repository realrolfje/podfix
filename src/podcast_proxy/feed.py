from __future__ import annotations

from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
import re
from typing import Any

import feedparser
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import PodcastConfig
from .utils import artwork_replacement, sanitize_filename, sha1_text


@dataclass(slots=True)
class Episode:
    guid: str
    title: str
    description: str
    published: str
    enclosure_url: str
    enclosure_type: str
    source_kind: str
    slug: str
    author: str | None
    original_link: str | None
    image_url: str | None
    explicit: str
    episode_number: int | None = None
    season_number: int | None = None
    episode_type: str | None = None
    duration_seconds: int | None = None


@dataclass(slots=True)
class FeedSnapshot:
    metadata: dict[str, Any]
    episodes: list[Episode]
    etag: str | None
    last_modified: str | None
    not_modified: bool = False
    resolved_mode: str = "news"
    upstream_episode_guids: set[str] | None = None


class InvalidFeedError(ValueError):
    """The upstream response did not contain a usable podcast feed."""


def make_session(config: PodcastConfig) -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": config.http.user_agent})
    retry = Retry(
        total=config.http.retries,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET", "HEAD"),
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def fetch_feed(
    session: requests.Session,
    config: PodcastConfig,
    previous_state: dict[str, Any],
    *,
    use_conditional_headers: bool = True,
) -> FeedSnapshot:
    headers: dict[str, str] = {}
    feed_state = previous_state.get("feed", {})
    if use_conditional_headers and feed_state.get("etag"):
        headers["If-None-Match"] = feed_state["etag"]
    if use_conditional_headers and feed_state.get("last_modified"):
        headers["If-Modified-Since"] = feed_state["last_modified"]

    response = session.get(
        config.upstream_feed_url,
        headers=headers,
        timeout=config.http.timeout_seconds,
    )
    if response.status_code == 304:
        return FeedSnapshot(
            metadata=feed_state.get("metadata", {}),
            episodes=[],
            etag=feed_state.get("etag"),
            last_modified=feed_state.get("last_modified"),
            not_modified=True,
        )
    response.raise_for_status()

    parsed = feedparser.parse(response.content)
    feed = parsed.feed
    entries = [entry for entry in parsed.entries if _has_enclosure(entry)]
    if not parsed.version or (
        not entries and (parsed.bozo or not str(feed.get("title", "")).strip())
    ):
        raise InvalidFeedError("upstream response did not contain a usable podcast feed")

    episodes = [_entry_to_episode(entry) for entry in entries]
    upstream_episode_guids = {episode.guid for episode in episodes}
    episodes = _filter_episodes(episodes, config)
    resolved_mode = _resolve_podcast_mode(feed, config.podcast_mode)
    episodes = sort_episodes(episodes, resolved_mode)

    metadata = {
        "title": feed.get("title", "Podcast Proxy"),
        "description": feed.get("subtitle")
        or feed.get("summary")
        or feed.get("description", ""),
        "author": feed.get("author"),
        "language": feed.get("language"),
        "category": _first_category(feed),
        "explicit": _normalize_explicit(_find_explicit(feed)),
        "image_url": _find_image(feed),
        "link": feed.get("link"),
        "itunes_type": _find_itunes_type(feed),
        "resolved_mode": resolved_mode,
    }
    return FeedSnapshot(
        metadata=metadata,
        episodes=episodes,
        etag=response.headers.get("ETag"),
        last_modified=response.headers.get("Last-Modified"),
        resolved_mode=resolved_mode,
        upstream_episode_guids=upstream_episode_guids,
    )


def cache_artwork(
    session: requests.Session,
    config: PodcastConfig,
    image_url: str,
) -> tuple[str, str | None]:
    response = session.get(image_url, timeout=config.http.timeout_seconds)
    response.raise_for_status()
    extension = _extension_for_content_type(
        response.headers.get("Content-Type", "")
    ) or Path(image_url).suffix or ".img"
    filename = f"artwork-{sha1_text(image_url)}{extension}"
    destination = config.public_images_dir / filename
    with artwork_replacement(destination, config.public_root_dir) as staged:
        staged.write_bytes(response.content)
    public_url = f"{config.public_base_url}/images/{filename}"
    return public_url, response.headers.get("Content-Type")


def _entry_to_episode(entry: Any) -> Episode:
    enclosure = entry.enclosures[0]
    guid = (
        entry.get("id")
        or entry.get("guid")
        or enclosure.get("href")
        or entry.get("link")
        or sha1_text(entry.get("title", "episode"))
    )
    enclosure_url = enclosure.get("href", "")
    content_type = enclosure.get("type", "") or ""
    source_kind = "video" if content_type.startswith("video/") else _kind_from_url(
        enclosure_url
    )
    slug_source = f"{entry.get('published', '')}-{entry.get('title', guid)}-{guid}"
    slug = sanitize_filename(slug_source)[:120] or sha1_text(guid)
    return Episode(
        guid=guid,
        title=entry.get("title", "Untitled Episode"),
        description=_episode_description(entry),
        published=entry.get("published", ""),
        enclosure_url=enclosure_url,
        enclosure_type=content_type,
        source_kind=source_kind,
        slug=slug,
        author=entry.get("author"),
        original_link=entry.get("link"),
        image_url=_find_image(entry),
        explicit=_normalize_explicit(_find_explicit(entry)),
        episode_number=_parse_optional_int(entry.get("itunes_episode")),
        season_number=_parse_optional_int(entry.get("itunes_season")),
        episode_type=_normalize_episode_type(entry.get("itunes_episodetype")),
        duration_seconds=_parse_duration_seconds(entry.get("itunes_duration")),
    )


def _episode_description(entry: Any) -> str:
    if entry.get("summary"):
        return entry.summary
    content = entry.get("content")
    if content:
        return content[0].get("value", "")
    return ""


def _has_enclosure(entry: Any) -> bool:
    return bool(entry.get("enclosures"))


def _first_category(feed: Any) -> str | None:
    tags = feed.get("tags") or []
    if not tags:
        return None
    return tags[0].get("term")


def _find_explicit(feed: Any) -> str | None:
    return (
        feed.get("itunes_explicit")
        or feed.get("explicit")
        or feed.get("tags", [{}])[0].get("itunes_explicit")
    )


def _normalize_explicit(value: object) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"yes", "true", "explicit"}:
        return "true"
    if normalized in {"no", "false", "clean"}:
        return "false"
    return "false"


def _parse_optional_int(value: object) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _normalize_episode_type(value: object) -> str | None:
    normalized = str(value or "").strip().lower()
    if normalized in {"full", "trailer", "bonus"}:
        return normalized
    return None


def _parse_duration_seconds(value: object) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    parts = text.split(":")
    try:
        numbers = [int(part.strip()) for part in parts]
    except ValueError:
        return None
    if any(number < 0 for number in numbers):
        return None
    if len(numbers) == 1:
        return numbers[0]
    if len(numbers) == 2:
        minutes, seconds = numbers
        return (minutes * 60) + seconds
    if len(numbers) == 3:
        hours, minutes, seconds = numbers
        return (hours * 3600) + (minutes * 60) + seconds
    return None


def _find_image(feed: Any) -> str | None:
    image = feed.get("image") or {}
    if isinstance(image, dict) and image.get("href"):
        return image["href"]
    return feed.get("itunes_image", {}).get("href") or feed.get("logo")


def _find_itunes_type(feed: Any) -> str | None:
    return feed.get("itunes_type")


def _extension_for_content_type(content_type: str) -> str | None:
    mapping = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/gif": ".gif",
        "image/webp": ".webp",
    }
    return mapping.get(content_type.split(";")[0].strip().lower())


def _kind_from_url(url: str) -> str:
    lower = url.lower()
    if lower.endswith((".mp4", ".m4v", ".mov", ".webm", ".mkv")):
        return "video"
    return "audio"


def sort_episodes(episodes: list[Episode], resolved_mode: str) -> list[Episode]:
    return sorted(
        episodes,
        key=lambda episode: _episode_sort_key(episode, resolved_mode),
        reverse=(resolved_mode == "news"),
    )


def _episode_sort_key(episode: Episode, resolved_mode: str) -> tuple[object, ...]:
    if resolved_mode == "story":
        published_key = _episode_key_by_date(episode)
        season = episode.season_number
        episode_number = episode.episode_number
        if season is not None:
            return (
                0,
                season,
                published_key,
                0 if episode_number is not None else 1,
                episode_number or 0,
                episode.guid,
            )
        if episode_number is not None:
            return (1, 0, published_key, 0, episode_number, episode.guid)
        return (2, 0, published_key, 1, 0, episode.guid)
    return _episode_key_by_date(episode)


def _episode_key_by_date(episode: Episode) -> tuple[int, str]:
    if not episode.published:
        return (0, episode.guid)
    try:
        return (1, parsedate_to_datetime(episode.published).isoformat())
    except (TypeError, ValueError, IndexError):
        return (0, episode.published)


def _filter_episodes(
    episodes: list[Episode],
    config: PodcastConfig,
) -> list[Episode]:
    if not config.episode_title_include:
        return episodes
    pattern = re.compile(config.episode_title_include, re.IGNORECASE)
    return [episode for episode in episodes if pattern.search(episode.title)]


def _resolve_podcast_mode(feed: Any, configured_mode: str) -> str:
    if configured_mode in {"news", "story"}:
        return configured_mode
    itunes_type = str(_find_itunes_type(feed) or "").strip().lower()
    if itunes_type == "serial":
        return "story"
    return "news"
