# Configuration

Podfix reads TOML configuration files. You can keep everything in one file or split shared and machine-specific settings across multiple files with `include`.

The repository setup uses `config.server.toml` for machine-specific settings on both local and hosted installs. Copy the server example to that filename and update the URL, output directory, media token, and credentials for your setup. The example includes the shared show list. [Server example](./config.server.example.toml) · [Shared show definitions](./config.shared.toml)

## Standalone Example

```toml
base_url = "https://podfix.example.com"
output_dir = "./output"
keep_original_downloads = false
cache_artwork = false
badge_artwork = false
max_episodes = 20
podcast_mode = "auto"
media_path_token = "media-change-me"

[http]
basic_auth_username = "podfix"
basic_auth_password = "change-me"

[[podcasts]]
slug = "example-news"
upstream_feed_url = "https://example.com/podcast/feed.xml"

[[podcasts]]
slug = "example-series"
upstream_feed_url = "https://example.com/series/feed.xml"
podcast_mode = "story"
max_episodes = "unlimited"
```

## Split Config Example

Shared config:

```toml
# config.shared.toml
keep_original_downloads = false
badge_artwork = true
max_episodes = 5
podcast_mode = "auto"

[[podcasts]]
slug = "example-news"
upstream_feed_url = "https://example.com/podcast/feed.xml"

[ffmpeg]
binary = "ffmpeg"
```

Machine-specific config:

```toml
# config.server.toml
include = "config.shared.toml"

base_url = "https://podfix.example.com"
output_dir = "./output"
media_path_token = "media-change-me"

[http]
basic_auth_username = "podfix"
basic_auth_password = "change-me"
```

## Merge Rules

- Included files are loaded first.
- Later included files override earlier ones. The current file takes precedence over its includes.
- Tables merge key by key. For example, a local `[ffmpeg]` setting inherits the other keys from the shared table.
- `[[podcasts]]` entries are combined in order, with included entries first. Use a unique slug for each show.
- `include` can be a single string or a list of strings.
- Include paths are resolved relative to the file that declares them.

## Top-Level Settings

### `base_url`

URL where listening devices can reach the generated library. For example, with `base_url = "https://podfix.example.com"`, a show’s feed is served at `https://podfix.example.com/<slug>/feed.xml`. For local use, match the port you pass to `serve`. After changing the URL, run `refresh` to rewrite the generated URLs.

### `output_dir`

Root directory used for generated data. Podfix writes feeds, pages, local artwork, and processed MP3s under `output_dir/data/published/`. Relative paths are resolved from the process’s working directory. When launched through `podfix.sh`, that directory is the repository root.

### `include`

Optional string or list of strings naming TOML files to merge before the current file.

### `keep_original_downloads`

If `true`, keep the original upstream media files under `output_dir/data/downloads/<slug>/`. The default is `false`.

### `cache_artwork`

If `true`, cache show and episode artwork locally without modification.

### `badge_artwork`

If `true`, cache artwork locally and stamp it with the blue `COMPRESSED` badge. This is independent of `cache_artwork`; enabling either setting causes artwork to be stored locally.

### `max_episodes`

Default size of the episode window for each show. In `news` mode it covers the newest episodes. In `story` mode it covers the beginning of the series. The window limits both new episodes selected by `sync` and episodes listed in the feed and show page.

Accepted values:

- Integer: keep a limited window.
- `"unlimited"` or `"all"`: use the full upstream feed for episode selection and retain all synced episodes.
- Omitted: equivalent to `"unlimited"`.

### `podcast_mode`

Default processing mode for podcasts that do not override it.

Accepted values:

- `news`
- `story`
- `auto`

### `media_path_token`

Path segment in episode MP3 URLs, which use `<base_url>/<media_path_token>/<slug>/episodes/`. Replace the default `media-change-me` with your own value. For nginx, use the same value in the MP3 location rule.

### `stale_threshold_days`

Number of days without a new episode before a feed is flagged as stale (`S`) in the run summary. Must be an integer of at least `1`. Defaults to `7`. Override per podcast for monthly shows (e.g. `30`) or completed series (e.g. `365`).

### `[http]`

This table configures outbound downloads and the login for the built-in server.

Supported keys:

- `user_agent`
- `timeout_seconds`, default `30`
- `retries`, default `2`
- `basic_auth_username` and `basic_auth_password`, used by `podfix serve` and defaulting to `podfix` and `change-me`

`podfix serve` requires the configured login for feeds and pages. It serves MP3s at their tokenized URLs without a login so podcast apps can stream them. If you serve the files through nginx, configure the login in nginx.

### `[ffmpeg]`

Default audio processing settings applied to all podcasts unless overridden per show.

Supported keys:

- `binary`
- `highpass_hz`
- `lowpass_hz`
- `compressor_threshold_db`
- `compressor_ratio`
- `attack_ms`
- `release_ms`
- `sample_rate_hz`
- `bitrate_kbps`
- `channels`
- `normalize`
- `loudness_target_lufs`
- `true_peak_db`
- `loudness_range_target`

## `[[podcasts]]` Entries

Each `[[podcasts]]` block defines one generated podcast.

### Required Keys

### `upstream_feed_url`

Source RSS feed for that podcast.

### Optional Keys

### `slug`

URL path segment and output folder name. If omitted, Podfix derives one from the feed URL.

### `podcast_mode`

Per-podcast override for the top-level `podcast_mode`.

### `max_episodes`

Per-podcast override for the top-level `max_episodes`.

### `keep_original_downloads`

Per-podcast override for the top-level setting.

### `cache_artwork`

Per-podcast override for the top-level setting.

### `badge_artwork`

Per-podcast override for the top-level setting.

### `stale_threshold_days`

Per-podcast override for the top-level setting.

### `episode_title_include`

Optional case-insensitive regular expression applied to episode titles after feed parsing and before episode windowing. This is intended for shared feeds that contain multiple series.

Example:

```toml
[[podcasts]]
slug = "olaf-zit-vast"
upstream_feed_url = "https://podcast.npo.nl/feed/argos-vriend-van-volkert.xml"
podcast_mode = "story"
max_episodes = "unlimited"
episode_title_include = "olaf zit vast"
```

If the expression is invalid, Podfix fails fast while loading the config.

### `ffmpeg = { ... }`

Inline per-podcast override for audio processing. Only the keys you specify are changed; all other values inherit from the top-level `[ffmpeg]` block.

Example:

```toml
[[podcasts]]
slug = "quiet-interviews"
upstream_feed_url = "https://example.com/interviews/feed.xml"
ffmpeg = { compressor_threshold_db = -24, compressor_ratio = "6", loudness_target_lufs = -14 }
```

## Mode Behavior

### `news`

- A regular `sync` processes at most one new or changed episode, starting with the newest eligible episode.
- Generated feeds and show pages are ordered newest to oldest.
- With `max_episodes`, Podfix keeps the newest `N` synced episodes and prunes anything older.

### `story`

- A regular `sync` processes at most one new or changed episode, starting at the beginning of the series.
- Generated feeds and show pages use serial order, with season metadata and publication dates used to order episodes.
- With `max_episodes`, Podfix works only within the oldest `N` upstream episodes. Newer episodes are ignored until you raise the limit or use `"unlimited"`.

### `auto`

- Uses RSS metadata when available.
- Currently `itunes:type = serial` maps to `story`.
- All other feeds fall back to `news`.

Use `sync --all-episodes` to process every new or changed episode within the show’s configured window. To backfill a series, use `story` mode with `max_episodes = "unlimited"`. Podfix can download episodes while they are still listed in the upstream feed.

## Audio Tuning Notes

### `compressor_threshold_db`

Lower values compress more of the signal.

### `compressor_ratio`

Higher values compress peaks more aggressively.

### `channels`

- `1`: mono output
- `2`: stereo output

### `normalize`

If `true`, apply `loudnorm` after compression.

### Loudness Target Settings

The `loudness_target_lufs`, `true_peak_db`, and `loudness_range_target` settings control the `loudnorm` target profile.

## Recommended Layout

- Commit `config.shared.toml` plus example machine-specific config files.
- Keep the machine-specific `config.server.toml` untracked. Pass its path with `--config` when running the CLI. The scheduled sync script uses this file by default and accepts a different path through `CONFIG_FILE`.
- Put portable podcast definitions in the shared file.
- Set `base_url`, `output_dir`, `media_path_token`, and `[http]` credentials in the machine-specific file.
