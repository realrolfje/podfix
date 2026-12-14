from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .artwork import process_artwork
from .config import AppConfig, PodcastConfig
from .feed import (
    Episode,
    FeedSnapshot,
    InvalidFeedError,
    cache_artwork,
    fetch_feed,
    make_session,
    sort_episodes,
)
from .media import (
    download_media,
    ensure_public_episode_path,
    transcode_media_with_options,
)
from .html import write_library_index, write_podcast_index
from .rss import write_feed
from .state import StateStore
from .utils import sanitize_filename, sha1_text


LOGGER = logging.getLogger(__name__)


@dataclass
class SyncResult:
    index_path: Path
    summaries: list[dict[str, Any]] = field(default_factory=list)


def sync(
    config: AppConfig,
    rebuild: bool = False,
    rebuild_images: bool = False,
    podcast_slugs: list[str] | None = None,
    clean_stale: bool = False,
    process_all_episodes: bool = False,
) -> SyncResult:
    selected_podcasts = _selected_podcasts(config, podcast_slugs)
    summary_by_slug: dict[str, dict[str, Any]] = {}
    for podcast in selected_podcasts:
        try:
            summary_by_slug[podcast.slug] = _sync_podcast(
                podcast,
                rebuild=rebuild,
                rebuild_images=rebuild_images,
                clean_stale=clean_stale,
                process_all_episodes=process_all_episodes,
            )
        except InvalidFeedError as exc:
            LOGGER.warning("skipping feed update for %s: %s", podcast.slug, exc)
    summaries: list[dict[str, Any]] = []
    for podcast in config.podcasts:
        summary = summary_by_slug.get(podcast.slug)
        if summary is None:
            summary = _summary_from_state(podcast)
        if summary is None:
            continue
        # Older syncs could publish a placeholder after parsing an invalid response.
        if summary["title"] == "Podcast Proxy" and not summary["episode_count"]:
            continue
        summaries.append(summary)
    summaries.sort(key=lambda item: str(item.get("title", "")).casefold())
    write_library_index(config, summaries)
    return SyncResult(index_path=config.public_index, summaries=summaries)


def _selected_podcasts(
    config: AppConfig,
    podcast_slugs: list[str] | None,
) -> list[PodcastConfig]:
    if not podcast_slugs:
        return config.podcasts
    requested = {slug.strip() for slug in podcast_slugs if slug.strip()}
    selected = [podcast for podcast in config.podcasts if podcast.slug in requested]
    found = {podcast.slug for podcast in selected}
    missing = sorted(requested - found)
    if missing:
        available = ", ".join(sorted(podcast.slug for podcast in config.podcasts))
        missing_display = ", ".join(missing)
        raise ValueError(
            f"unknown podcast slug(s): {missing_display}. Available slugs: {available}"
        )
    return selected


def _summary_from_state(config: PodcastConfig) -> dict[str, Any] | None:
    state_store = StateStore(config.state_file)
    state = state_store.load()
    enclosure_url_version = _state_enclosure_url_version(state)
    metadata = _normalize_metadata_urls(config, state.get("feed", {}).get("metadata", {}))
    if not metadata:
        return None
    episode_state = dict(state.get("episodes", {}))
    state_changed = _prepare_episode_state_for_render(
        config,
        episode_state,
        enclosure_url_version,
    )
    state_changed = (
        _drop_unavailable_episode_state(config, episode_state) or state_changed
    )
    metadata_changed = metadata != state.get("feed", {}).get("metadata", {})
    if state_changed or metadata_changed:
        next_state = dict(state)
        next_state["episodes"] = episode_state
        next_feed = dict(next_state.get("feed", {}))
        next_feed["metadata"] = metadata
        next_state["feed"] = next_feed
        state_store.save(next_state)
    episode_records = _renderable_records(
        episode_state.values(),
        _resolved_mode(metadata),
        config.max_episodes,
    )
    episode_records = _available_episode_records(config, episode_records)
    episode_records = [
        _normalize_record_urls(config, record, enclosure_url_version)
        for record in episode_records
    ]
    _report_stale_public_files(
        config,
        metadata,
        episode_state.values(),
    )
    return _podcast_summary(config, metadata, episode_records)


def _sync_podcast(
    config: PodcastConfig,
    rebuild: bool,
    rebuild_images: bool,
    clean_stale: bool,
    process_all_episodes: bool,
) -> dict[str, Any]:
    state_store = StateStore(config.state_file)
    state = state_store.load()
    enclosure_url_version = _next_enclosure_url_version(state, rebuild=rebuild)
    processed_episodes = 0

    session = make_session(config)
    snapshot = fetch_feed(session, config, state)
    if snapshot.not_modified:
        LOGGER.info(
            "feed not modified for %s; checking current feed for backlog progress",
            config.slug,
        )
        snapshot = fetch_feed(
            session,
            config,
            state,
            use_conditional_headers=False,
        )
        if snapshot.not_modified:
            metadata = _normalize_metadata_urls(
                config, state.get("feed", {}).get("metadata", {})
            )
            if not metadata:
                raise InvalidFeedError("upstream returned HTTP 304 without cached feed metadata")
            episode_state = dict(state.get("episodes", {}))
            state_changed = _prepare_episode_state_for_render(
                config,
                episode_state,
                enclosure_url_version,
            )
            state_changed = (
                _drop_unavailable_episode_state(config, episode_state) or state_changed
            )
            metadata_changed = metadata != state.get("feed", {}).get("metadata", {})
            if state_changed or metadata_changed:
                next_state = dict(state)
                next_state["episodes"] = episode_state
                next_feed = dict(next_state.get("feed", {}))
                next_feed["metadata"] = metadata
                next_state["feed"] = next_feed
                next_state["enclosure_url_version"] = enclosure_url_version
                state_store.save(next_state)
            episode_records = _renderable_records(
                episode_state.values(),
                _resolved_mode(metadata),
                config.max_episodes,
            )
            episode_records = _available_episode_records(config, episode_records)
            episode_records = [
                _normalize_record_urls(config, record, enclosure_url_version)
                for record in episode_records
            ]
            write_feed(config, metadata, episode_records)
            write_podcast_index(config, metadata, episode_records)
            _report_stale_public_files(
                config,
                metadata,
                episode_state.values(),
                delete_files=clean_stale,
            )
            summary = _podcast_summary(config, metadata, episode_records)
            summary["processed_episodes"] = processed_episodes
            return summary

    metadata = _process_metadata_artwork(
        session,
        config,
        dict(snapshot.metadata),
        previous_image_url=state.get("feed", {}).get("metadata", {}).get("image_url"),
    )
    latest_feed_episode = _latest_published_at(episode.published for episode in snapshot.episodes)
    if latest_feed_episode is not None:
        metadata["latest_feed_episode"] = latest_feed_episode.timestamp()

    episode_state = dict(state.get("episodes", {}))
    previous_mode = _resolved_mode(state.get("feed", {}).get("metadata", {}))
    next_episode_state: dict[str, dict[str, Any]] = dict(episode_state)
    episodes = snapshot.episodes
    if not rebuild:
        eligible_guids = _retained_episode_guids(snapshot, episode_state, config.max_episodes)
        episodes = [episode for episode in episodes if episode.guid in eligible_guids]
    if rebuild_images:
        next_episode_state = _rebuild_episode_artwork(
            session,
            config,
            episodes,
            episode_state,
            snapshot.resolved_mode,
            enclosure_url_version,
        )
        episodes_to_process: list[Episode] = []
    else:
        _refresh_missing_episode_artwork(
            session,
            config,
            episodes,
            next_episode_state,
            snapshot.resolved_mode,
            config.max_episodes,
        )
        episodes_to_process = _episodes_to_process(
            episodes,
            episode_state,
            snapshot.resolved_mode,
            previous_mode,
            config.max_episodes,
            rebuild,
            process_all_episodes,
        )

    for episode in episodes_to_process:
        previous = episode_state.get(episode.guid)
        signature = _episode_signature(episode)
        if previous and _record_matches_episode(previous, episode) and not rebuild:
            if _has_public_copy(config, previous):
                LOGGER.info("skip existing episode for %s: %s", config.slug, episode.title)
                next_episode_state[episode.guid] = _merge_episode_metadata(
                    previous,
                    episode,
                    signature=signature,
                    source_signature=_source_signature(episode),
                )
                continue
            LOGGER.warning(
                "public episode missing for %s, rebuilding: %s",
                config.slug,
                episode.title,
            )
        try:
            LOGGER.info("processing %s: %s", config.slug, episode.title)
            image_url = _process_episode_artwork(
                session,
                config,
                episode.image_url,
                previous_image_url=previous.get("image_url") if previous else None,
            )
            source_path = download_media(session, config, episode)
            downloaded_at = source_path.stat().st_mtime
            public_path = transcode_media_with_options(
                config,
                source_path,
                episode,
                force=rebuild,
            )
            public_name = _desired_processed_name(config, {"guid": episode.guid})
            next_episode_state[episode.guid] = {
                **asdict(episode),
                "image_url": image_url,
                "signature": signature,
                "source_signature": _source_signature(episode),
                "downloaded_at": downloaded_at,
                "processed_file": public_name,
                "public_media_file": config.public_media_relative_path(public_name),
                "enclosure_url": _local_episode_url(
                    config,
                    config.public_media_relative_path(public_name),
                    enclosure_url_version,
                ),
                "enclosure_length": public_path.stat().st_size,
                "enclosure_type": "audio/mpeg",
            }
            processed_episodes += 1
        except Exception as exc:  # noqa: BLE001
            LOGGER.error("episode failed for %s: %s (%s)", config.slug, episode.title, exc)
            if previous:
                next_episode_state[episode.guid] = previous

    if not rebuild:
        next_episode_state = {
            guid: record for guid, record in next_episode_state.items() if guid in eligible_guids
        }
    _prepare_episode_state_for_render(
        config,
        next_episode_state,
        enclosure_url_version,
    )
    _drop_unavailable_episode_state(config, next_episode_state)
    ordered_records = _renderable_records(
        next_episode_state.values(),
        snapshot.resolved_mode,
        config.max_episodes,
    )
    _ensure_public_files_for_records(config, ordered_records)
    ordered_records = _available_episode_records(config, ordered_records)
    ordered_records = [
        _normalize_record_urls(config, record, enclosure_url_version)
        for record in ordered_records
    ]
    metadata = _normalize_metadata_urls(config, metadata)
    write_feed(config, metadata, ordered_records)
    write_podcast_index(config, metadata, ordered_records)

    next_state = {
        "feed": {
            "etag": snapshot.etag,
            "last_modified": snapshot.last_modified,
            "metadata": metadata,
        },
        "enclosure_url_version": enclosure_url_version,
        "episodes": next_episode_state,
    }
    state_store.save(next_state)

    _report_stale_public_files(
        config,
        metadata,
        next_episode_state.values(),
        delete_files=clean_stale,
        upstream_artwork_urls=[
            snapshot.metadata.get("image_url"),
            *(
                episode.image_url
                for episode in _eligible_feed_window(
                    episodes, snapshot.resolved_mode, config.max_episodes
                )
            ),
        ],
    )
    summary = _podcast_summary(config, metadata, ordered_records)
    summary["processed_episodes"] = processed_episodes
    return summary


def _process_metadata_artwork(
    session: Any,
    config: PodcastConfig,
    metadata: dict[str, Any],
    *,
    previous_image_url: str | None = None,
) -> dict[str, Any]:
    image_url = metadata.get("image_url")
    if not (config.cache_artwork or config.badge_artwork):
        return metadata
    if not image_url:
        if previous := _existing_local_artwork_url(config, previous_image_url):
            metadata["image_url"] = previous
        return metadata
    try:
        if config.badge_artwork:
            metadata["image_url"] = process_artwork(session, config, image_url)
        else:
            cached_url, _ = cache_artwork(session, config, image_url)
            metadata["image_url"] = cached_url
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("artwork cache failed for %s: %s", config.slug, exc)
        metadata["image_url"] = _existing_local_artwork_url(config, previous_image_url) or image_url
    return metadata


def _process_episode_artwork(
    session: Any,
    config: PodcastConfig,
    image_url: str | None,
    *,
    previous_image_url: str | None = None,
) -> str | None:
    if not (config.cache_artwork or config.badge_artwork):
        return image_url
    if not image_url:
        return _existing_local_artwork_url(config, previous_image_url)
    try:
        if config.badge_artwork:
            return process_artwork(session, config, image_url)
        cached_url, _ = cache_artwork(session, config, image_url)
        return cached_url
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("episode artwork cache failed for %s: %s", config.slug, exc)
        return _existing_local_artwork_url(config, previous_image_url) or image_url


def _existing_local_artwork_url(config: PodcastConfig, url: str | None) -> str | None:
    if not url:
        return None
    normalized = _normalize_local_artwork_url(config, url)
    path = _local_public_path_from_url(config, normalized)
    return normalized if path is not None and path.is_file() else None


def _rebuild_episode_artwork(
    session: Any,
    config: PodcastConfig,
    episodes: list[Episode],
    episode_state: dict[str, dict[str, Any]],
    resolved_mode: str,
    enclosure_url_version: int,
) -> dict[str, dict[str, Any]]:
    next_episode_state = dict(episode_state)
    for episode in _eligible_feed_window(episodes, resolved_mode, config.max_episodes):
        previous = episode_state.get(episode.guid)
        if not previous:
            continue
        LOGGER.info("rebuilding artwork for %s: %s", config.slug, episode.title)
        rebuilt_record = {
            **previous,
            "image_url": _process_episode_artwork(
                session,
                config,
                episode.image_url,
                previous_image_url=previous.get("image_url"),
            ),
        }
        rebuilt_record = _merge_episode_metadata(
            rebuilt_record,
            episode,
            signature=_episode_signature(episode),
            source_signature=_source_signature(episode),
        )
        desired_processed_name = _desired_processed_name(config, {"guid": episode.guid})
        processed_name = desired_processed_name or str(previous.get("processed_file") or "").strip()
        if processed_name:
            rebuilt_record["processed_file"] = processed_name
            rebuilt_record["public_media_file"] = config.public_media_relative_path(
                processed_name
            )
            rebuilt_record["enclosure_url"] = _local_episode_url(
                config,
                rebuilt_record["public_media_file"],
                enclosure_url_version,
            )
        next_episode_state[episode.guid] = rebuilt_record
    return next_episode_state


def _refresh_missing_episode_artwork(
    session: Any,
    config: PodcastConfig,
    episodes: list[Episode],
    episode_state: dict[str, dict[str, Any]],
    resolved_mode: str,
    max_episodes: int | None,
) -> bool:
    changed = False
    for episode in _eligible_feed_window(episodes, resolved_mode, max_episodes):
        previous = episode_state.get(episode.guid)
        if not previous or not _record_matches_episode(previous, episode):
            continue
        merged = _merge_episode_metadata(
            previous,
            episode,
            signature=_episode_signature(episode),
            source_signature=_source_signature(episode),
        )
        if merged != previous:
            episode_state[episode.guid] = merged
            previous = merged
            changed = True
        image_url = previous.get("image_url")
        if _has_public_artwork_copy(config, image_url):
            continue
        LOGGER.warning(
            "public artwork missing for %s, refreshing artwork: %s",
            config.slug,
            episode.title,
        )
        previous["image_url"] = _process_episode_artwork(
            session,
            config,
            episode.image_url,
        )
        changed = True
    return changed


def _merge_episode_metadata(
    record: dict[str, Any],
    episode: Episode,
    *,
    signature: str,
    source_signature: str,
) -> dict[str, Any]:
    merged = {
        **record,
        "signature": signature,
        "source_signature": source_signature,
    }
    for field in ("episode_number", "season_number", "episode_type", "duration_seconds"):
        value = getattr(episode, field)
        if value is None:
            merged.pop(field, None)
        else:
            merged[field] = value
    return merged


def _podcast_summary(
    config: PodcastConfig,
    metadata: dict[str, Any],
    episode_records: list[dict[str, Any]],
) -> dict[str, Any]:
    latest_published = _latest_published_at(record.get("published") for record in episode_records)
    latest_episode = metadata.get("latest_feed_episode")
    if latest_episode is None and latest_published is not None:
        latest_episode = latest_published.timestamp()

    download_times = []
    for record in episode_records:
        downloaded_at = record.get("downloaded_at")
        if downloaded_at is None:
            # Older state has no download timestamp. Use the published file as an estimate.
            try:
                downloaded_at = (config.public_episodes_dir / record["processed_file"]).stat().st_mtime
            except (KeyError, OSError):
                continue
        download_times.append(downloaded_at)

    return {
        "slug": config.slug,
        "title": metadata.get("title", config.slug),
        "description": metadata.get("description", ""),
        "image_url": metadata.get("image_url"),
        "resolved_mode": _resolved_mode(metadata),
        "feed_url": config.feed_url,
        "index_url": config.index_url,
        "episode_count": len(episode_records),
        "latest_published": latest_published,
        "latest_episode": latest_episode,
        "latest_download": max(download_times, default=None),
        "stale_threshold_days": config.stale_threshold_days,
        "processed_episodes": 0,
    }


def _latest_published_at(
    publication_dates: Iterable[object],
) -> datetime | None:
    latest: datetime | None = None
    for value in publication_dates:
        published = str(value or "")
        if not published:
            continue
        try:
            parsed = parsedate_to_datetime(published)
        except (TypeError, ValueError, IndexError):
            continue
        if parsed is None:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        if latest is None or parsed > latest:
            latest = parsed
    return latest


def _normalize_metadata_urls(
    config: PodcastConfig,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    normalized = dict(metadata)
    if normalized.get("image_url"):
        normalized_image_url = _normalize_local_artwork_url(
            config, normalized["image_url"]
        )
        normalized["image_url"] = _clear_missing_local_artwork_url(
            config,
            normalized_image_url,
        )
    return normalized


def _normalize_record_urls(
    config: PodcastConfig,
    record: dict[str, Any],
    enclosure_url_version: int,
) -> dict[str, Any]:
    normalized = dict(record)
    if normalized.get("image_url"):
        normalized_image_url = _normalize_local_artwork_url(
            config, normalized["image_url"]
        )
        normalized["image_url"] = _clear_missing_local_artwork_url(
            config,
            normalized_image_url,
        )
    published_relative_path = _public_media_relative_path(
        config,
        normalized.get("public_media_file"),
        normalized.get("processed_file"),
    )
    if published_relative_path:
        normalized["public_media_file"] = published_relative_path
    if normalized.get("enclosure_url") or published_relative_path:
        normalized["enclosure_url"] = _normalize_local_episode_url(
            config,
            normalized.get("enclosure_url", ""),
            published_relative_path,
            normalized.get("processed_file"),
            enclosure_url_version,
        )
    return normalized


def _normalize_local_artwork_url(config: PodcastConfig, url: str) -> str:
    legacy_prefix = f"{config.base_url}/images/"
    if str(url).startswith(legacy_prefix):
        return f"{config.public_base_url}/images/{str(url)[len(legacy_prefix):]}"
    return str(url)


def _normalize_local_episode_url(
    config: PodcastConfig,
    url: str,
    public_media_file: object,
    processed_file: object,
    enclosure_url_version: int,
) -> str:
    published_relative_path = _public_media_relative_path(
        config,
        public_media_file,
        processed_file,
    )
    if published_relative_path:
        return _local_episode_url(
            config,
            published_relative_path,
            enclosure_url_version,
        )
    processed_name = str(processed_file or "").strip()
    if processed_name:
        return _local_episode_url(
            config,
            config.public_media_relative_path(processed_name),
            enclosure_url_version,
        )
    legacy_prefix = f"{config.base_url}/episodes/"
    if str(url).startswith(legacy_prefix):
        processed_name = Path(urlsplit(str(url)).path).name
        if processed_name:
            return _local_episode_url(
                config,
                config.public_media_relative_path(processed_name),
                enclosure_url_version,
            )
        return _with_enclosure_url_version(
            f"{config.public_base_url}/episodes/{str(url)[len(legacy_prefix):]}",
            enclosure_url_version,
        )
    return str(url)


def _local_episode_url(
    config: PodcastConfig,
    public_media_file: str,
    enclosure_url_version: int,
) -> str:
    return _with_enclosure_url_version(
        f"{config.base_url}/{public_media_file.strip('/')}",
        enclosure_url_version,
    )


def _public_media_relative_path(
    config: PodcastConfig,
    public_media_file: object,
    processed_file: object,
) -> str:
    stored_path = str(public_media_file or "").strip().strip("/")
    if stored_path:
        return stored_path
    processed_name = str(processed_file or "").strip()
    if processed_name:
        return config.public_media_relative_path(processed_name)
    return ""


def _desired_processed_name(config: PodcastConfig, record: dict[str, Any]) -> str:
    guid = str(record.get("guid") or "").strip()
    if guid:
        return config.published_episode_filename(guid)
    processed_name = str(record.get("processed_file") or "").strip()
    return processed_name or "episode.mp3"


def _with_enclosure_url_version(url: str, enclosure_url_version: int) -> str:
    if enclosure_url_version <= 0:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}v={enclosure_url_version}"


def _state_enclosure_url_version(state: dict[str, Any]) -> int:
    value = state.get("enclosure_url_version")
    try:
        version = int(value)
    except (TypeError, ValueError):
        return 0
    return max(version, 0)


def _next_enclosure_url_version(state: dict[str, Any], *, rebuild: bool) -> int:
    current = _state_enclosure_url_version(state)
    if rebuild:
        return current + 1
    return current


def _has_public_copy(config: PodcastConfig, record: dict[str, Any]) -> bool:
    processed_name = str(record.get("processed_file") or "").strip()
    if not processed_name:
        return False
    public_media_file = _public_media_relative_path(
        config,
        record.get("public_media_file"),
        processed_name,
    )
    public_path = ensure_public_episode_path(
        config,
        processed_name,
        public_media_file or None,
    )
    if public_path is None:
        return False
    record["public_media_file"] = public_media_file
    return True


def _has_public_artwork_copy(config: PodcastConfig, image_url: object) -> bool:
    image_path = _local_public_path_from_url(config, image_url)
    if image_path is None:
        return True
    return image_path.exists()


def _ensure_public_files_for_records(
    config: PodcastConfig,
    records: list[dict[str, Any]],
) -> None:
    for record in records:
        processed_name = str(record.get("processed_file") or "").strip()
        if processed_name:
            desired_processed_name = _desired_processed_name(config, record)
            desired_public_media_file = config.public_media_relative_path(
                desired_processed_name
            )
            public_path = ensure_public_episode_path(
                config,
                processed_name,
                str(record.get("public_media_file") or "").strip() or None,
                desired_processed_name,
                desired_public_media_file,
            )
            record["processed_file"] = desired_processed_name
            record["public_media_file"] = desired_public_media_file


def _available_episode_records(
    config: PodcastConfig,
    records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    available_records: list[dict[str, Any]] = []
    for record in records:
        processed_name = str(record.get("processed_file") or "").strip()
        if not processed_name:
            LOGGER.warning(
                "omitting episode from %s feed because it has no processed file: %s",
                config.slug,
                record.get("guid") or record.get("title") or "<unknown>",
            )
            continue
        desired_processed_name = _desired_processed_name(config, record)
        desired_public_media_file = config.public_media_relative_path(
            desired_processed_name
        )
        public_path = ensure_public_episode_path(
            config,
            processed_name,
            str(record.get("public_media_file") or "").strip() or None,
            desired_processed_name,
            desired_public_media_file,
        )
        if public_path is None or not public_path.exists():
            LOGGER.warning(
                "omitting episode from %s feed because published file is missing: %s",
                config.slug,
                record.get("guid") or record.get("title") or "<unknown>",
            )
            continue
        record["processed_file"] = desired_processed_name
        record["public_media_file"] = desired_public_media_file
        record["enclosure_length"] = public_path.stat().st_size
        available_records.append(record)
    return available_records


def _prepare_episode_state_for_render(
    config: PodcastConfig,
    episode_state: dict[str, dict[str, Any]],
    enclosure_url_version: int,
) -> bool:
    changed = False
    for record in episode_state.values():
        if record.get("image_url"):
            normalized_image_url = _normalize_local_artwork_url(
                config,
                str(record["image_url"]),
            )
            next_image_url = _clear_missing_local_artwork_url(
                config,
                normalized_image_url,
            )
            if next_image_url != record.get("image_url"):
                record["image_url"] = next_image_url
                changed = True

        processed_name = str(record.get("processed_file") or "").strip()
        if not processed_name:
            continue
        desired_processed_name = _desired_processed_name(config, record)
        desired_public_media_file = config.public_media_relative_path(
            desired_processed_name
        )
        public_path = ensure_public_episode_path(
            config,
            processed_name,
            str(record.get("public_media_file") or "").strip() or None,
            desired_processed_name,
            desired_public_media_file,
        )
        if processed_name != desired_processed_name:
            record["processed_file"] = desired_processed_name
            processed_name = desired_processed_name
            changed = True

        public_media_file = _public_media_relative_path(
            config,
            record.get("public_media_file"),
            processed_name,
        )
        if public_media_file != desired_public_media_file:
            public_media_file = desired_public_media_file
        if record.get("public_media_file") != public_media_file:
            record["public_media_file"] = public_media_file
            changed = True
        normalized_enclosure_url = _normalize_local_episode_url(
            config,
            str(record.get("enclosure_url") or ""),
            public_media_file,
            processed_name,
            enclosure_url_version,
        )
        if normalized_enclosure_url != record.get("enclosure_url"):
            record["enclosure_url"] = normalized_enclosure_url
            changed = True
    return changed


def _drop_unavailable_episode_state(
    config: PodcastConfig,
    episode_state: dict[str, dict[str, Any]],
) -> bool:
    removed_guids: list[str] = []
    for guid, record in episode_state.items():
        processed_name = str(record.get("processed_file") or "").strip()
        if not processed_name:
            removed_guids.append(guid)
            LOGGER.warning(
                "dropping %s state because it has no processed file: %s",
                config.slug,
                guid,
            )
            continue
        public_media_file = str(record.get("public_media_file") or "").strip().strip("/")
        if not public_media_file:
            public_media_file = config.public_media_relative_path(processed_name)
        public_path = ensure_public_episode_path(
            config,
            processed_name,
            public_media_file or None,
        )
        if public_path is None or not public_path.exists():
            removed_guids.append(guid)
            LOGGER.warning(
                "dropping %s state because published file is missing: %s",
                config.slug,
                guid,
            )
    for guid in removed_guids:
        episode_state.pop(guid, None)
    return bool(removed_guids)


def _report_stale_public_files(
    config: PodcastConfig,
    metadata: dict[str, Any],
    episode_records: Collection[dict[str, Any]],
    *,
    delete_files: bool = False,
    upstream_artwork_urls: Collection[str | None] | None = None,
) -> None:
    expected_files = {
        config.public_feed.resolve(),
        config.public_index.resolve(),
    }
    for image_url in [metadata.get("image_url")] + [
        record.get("image_url") for record in episode_records
    ]:
        image_path = _local_public_path_from_url(config, image_url)
        if image_path is not None:
            expected_files.add(image_path.resolve())
    for record in episode_records:
        public_media_file = str(record.get("public_media_file") or "").strip().strip("/")
        if not public_media_file:
            continue
        expected_files.add((config.public_root_dir / public_media_file).resolve())

    candidate_roots = [
        config.public_dir,
        config.public_media_root_dir / config.slug,
    ]
    # Episodes awaiting audio can still need their cached artwork on a later sync.
    upstream_artwork_stems = {
        f"artwork-{sha1_text(url)}" for url in upstream_artwork_urls or () if url
    }

    seen: set[Path] = set()
    for root in candidate_roots:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            if resolved not in expected_files:
                if path.parent == config.public_images_dir and (
                    upstream_artwork_urls is None or path.stem in upstream_artwork_stems
                ):
                    continue
                if delete_files:
                    path.unlink()
                    LOGGER.warning(
                        "deleted stale published file for %s: %s",
                        config.slug,
                        path,
                    )
                else:
                    LOGGER.warning("stale published file for %s: %s", config.slug, path)
    if delete_files:
        for root in reversed(candidate_roots):
            _prune_empty_directories(root)


def _local_public_path_from_url(config: PodcastConfig, url: object) -> Path | None:
    value = str(url or "").strip()
    if not value:
        return None
    public_base = f"{config.public_base_url}/"
    if value.startswith(public_base):
        relative_path = value[len(public_base) :].strip("/")
        if relative_path:
            return config.public_dir / relative_path
    return None


def _clear_missing_local_artwork_url(
    config: PodcastConfig,
    image_url: object,
) -> str | None:
    value = str(image_url or "").strip()
    if not value:
        return None
    if _has_public_artwork_copy(config, value):
        return value
    LOGGER.warning(
        "clearing missing local artwork reference for %s: %s",
        config.slug,
        value,
    )
    return None


def _prune_empty_directories(root: Path) -> None:
    if not root.exists():
        return
    for path in sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True):
        try:
            path.rmdir()
        except OSError:
            continue


def _episode_signature(episode: Episode) -> str:
    return "|".join(
        [episode.guid, episode.enclosure_type, episode.published, episode.title]
    )


def _source_signature(episode: Episode) -> str:
    return "|".join(
        [episode.enclosure_url, episode.enclosure_type, episode.published, episode.title]
    )


def _record_matches_episode(record: dict[str, Any], episode: Episode) -> bool:
    current_signature = _episode_signature(episode)
    source_signature = _source_signature(episode)
    stored_signature = record.get("signature")
    stored_source_signature = record.get("source_signature")
    return (
        stored_signature == current_signature
        or stored_signature == source_signature
        or stored_source_signature == source_signature
    )


def _episodes_to_process(
    episodes: list[Episode],
    episode_state: dict[str, dict[str, Any]],
    resolved_mode: str,
    previous_mode: str,
    max_episodes: int | None,
    rebuild: bool,
    process_all_episodes: bool,
) -> list[Episode]:
    if rebuild:
        return _episodes_to_rebuild(episodes, episode_state)
    if not episodes:
        return []
    if process_all_episodes:
        eligible_episodes = _eligible_feed_window(episodes, resolved_mode, max_episodes)
        return [
            episode
            for episode in eligible_episodes
            if (
                (previous := episode_state.get(episode.guid)) is None
                or not _record_matches_episode(previous, episode)
            )
        ]
    if resolved_mode == "story" and previous_mode != "story":
        for episode in episodes:
            previous = episode_state.get(episode.guid)
            if not previous or not _record_matches_episode(previous, episode):
                return [episode]
    for episode in _eligible_feed_window(episodes, resolved_mode, max_episodes):
        previous = episode_state.get(episode.guid)
        if not previous or not _record_matches_episode(previous, episode):
            return [episode]
    return []


def _episodes_to_rebuild(
    episodes: list[Episode],
    episode_state: dict[str, dict[str, Any]],
) -> list[Episode]:
    known_guids = set(episode_state)
    if not known_guids:
        return []
    return [episode for episode in episodes if episode.guid in known_guids]


def _eligible_feed_window(
    episodes: list[Episode],
    resolved_mode: str,
    max_episodes: int | None,
) -> list[Episode]:
    ordered_episodes = _sort_episodes(episodes, resolved_mode)
    if max_episodes is not None:
        return ordered_episodes[:max_episodes]
    return ordered_episodes


def _retained_episode_guids(
    snapshot: FeedSnapshot,
    episode_state: dict[str, dict[str, Any]],
    max_episodes: int | None,
) -> set[str]:
    upstream_episode_guids = snapshot.upstream_episode_guids
    if upstream_episode_guids is None:
        upstream_episode_guids = {episode.guid for episode in snapshot.episodes}
    candidates = {
        guid: record for guid, record in episode_state.items() if guid not in upstream_episode_guids
    }
    if max_episodes is None:
        return set(candidates).union(episode.guid for episode in snapshot.episodes)
    for episode in snapshot.episodes:
        candidates[episode.guid] = {
            "guid": episode.guid,
            "published": episode.published,
            "episode_number": episode.episode_number,
            "season_number": episode.season_number,
        }
    ordered = sorted(
        candidates,
        key=lambda guid: _record_sort_key(candidates[guid], snapshot.resolved_mode),
        reverse=(snapshot.resolved_mode == "news"),
    )
    return set(ordered[:max_episodes])


def _renderable_records(
    records: Any,
    resolved_mode: str,
    max_episodes: int | None,
) -> list[dict[str, Any]]:
    ordered = sorted(
        (dict(record) for record in records),
        key=lambda record: _record_sort_key(record, resolved_mode),
        reverse=(resolved_mode == "news"),
    )
    if max_episodes is not None:
        return ordered[:max_episodes]
    return ordered


def _record_sort_key(record: dict[str, Any], resolved_mode: str) -> tuple[object, ...]:
    if resolved_mode == "story":
        published_key = _published_record_sort_key(record)
        season = _optional_int(record.get("season_number"))
        episode = _optional_int(record.get("episode_number"))
        guid = str(record.get("guid", ""))
        if season is not None:
            return (
                0,
                season,
                published_key,
                0 if episode is not None else 1,
                episode or 0,
                guid,
            )
        if episode is not None:
            return (1, 0, published_key, 0, episode, guid)
        return (2, 0, published_key, 1, 0, guid)
    return _published_record_sort_key(record)


def _published_record_sort_key(record: dict[str, Any]) -> tuple[int, str]:
    published = str(record.get("published", ""))
    if not published:
        return (0, str(record.get("guid", "")))
    try:
        return (1, parsedate_to_datetime(published).isoformat())
    except (TypeError, ValueError, IndexError):
        return (0, published)


def _sort_episodes(episodes: list[Episode], resolved_mode: str) -> list[Episode]:
    return sort_episodes(episodes, resolved_mode)


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _resolved_mode(metadata: dict[str, Any]) -> str:
    mode = str(metadata.get("resolved_mode") or "").strip().lower()
    if mode in {"news", "story"}:
        return mode
    itunes_type = str(metadata.get("itunes_type") or "").strip().lower()
    if itunes_type == "serial":
        return "story"
    return "news"
