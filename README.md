<img src="./podfix-logo.png" alt="Podfix logo" align="right" width="180">

# Podfix

Are you tired of listening to podcasts WiTH voluME LEVELS ALl oVER tHe PLAce? Does your podcast contain thumping bass that shatters your car windows while you are trying to listen to an interesting interview? Is the podcast maybe video but you only want to listen to the audio in your car without distraction? Then you need `podfix`.

`podfix` is a self-hosted podcast repair tool for people who are tired of amateur podcasts with muddy audio, uneven speaker volume, and constant reach-for-the-volume-button moments. It downloads episodes, removes video, cleans them up with `ffmpeg`, reduces size, and publishes replacement RSS feeds that point at the processed MP3 files for your listening pleasure.

## Why Podfix Exists

Podfix started as a personal fix for podcasts with uneven volume, muddy speech, and video-only feeds. The longer write-up is on [rolfje.com](https://www.rolfje.com/2026/04/01/the-podcast-problem-fixed/).

## DISCLAIMER

This project is intended for personal, private use on your own machine or personal server.

Do not treat the generated feed or processed MP3 files as something you can publish publicly or redistribute to other people. If you run this tool, prefer a setup that is clearly private:

- host it only for yourself
- keep it behind authentication such as HTTP Basic Auth
- use an unlisted URL in addition to access control, not instead of it
- disable indexing and directory listing on the server

If you want multiple people to use processed feeds, get proper legal advice first. A hidden URL alone is not the same thing as a private personal-use setup.

See [Private nginx hosting](#private-nginx-hosting) below for an example setup with HTTP Basic Auth.

## Features

- Fetches and parses upstream RSS feeds
- Supports multiple podcasts from one TOML config file
- Keeps local state so unchanged episodes are skipped on normal sync runs
- Downloads audio or video enclosures
- Transcodes everything to MP3 with spoken-word defaults, compression, and optional loudness normalization
- Regenerates one output feed per configured podcast under a static `published/` directory
- Can cache and badge artwork locally with a blue `COMPRESSED` pill
- Preserves show artwork and per-episode artwork in the generated feed
- Generates a root landing page that lists all configured podcasts
- Provides `sync`, `refresh`, `rebuild`, and `serve` CLI commands

## Layout

The generated output tree looks like this:

```text
output/
  data/
    published/
      index.html
      media-change-me/
        dai-carter/
          episodes/
      dai-carter/
        index.html
        feed.xml
        images/
    state/
    cache/
    downloads/
```

Each configured podcast gets its own subdirectory under `published/`. The root `published/index.html` lists all shows and links to each feed page.

Only published MP3s are retained under `published/<media_path_token>/<slug>/episodes/` by default. If `keep_original_downloads = true`, the original source files are also kept under `downloads/<slug>/` for debugging.

Serve `output/data/published/` with `podfix serve` or a [private static web server](#private-nginx-hosting).

## Requirements

- Python 3.11+
- `ffmpeg` available on `PATH`, or point `ffmpeg.binary` at it in config

## Quick start

This quick start sets up Podfix on your own machine at `http://localhost:8080`. If you already have a server setup, use its existing `config.server.toml` and go straight to [Usage](#usage).

From the repository root, copy the example to the configuration file used by the commands below:

```bash
cp -n config.server.example.toml config.server.toml
```

In `config.server.toml`, set `base_url = "http://localhost:8080"` and `output_dir = "./output"` for local use. Set your own `media_path_token` and `[http]` credentials.

Sync one show and start the local server:

```bash
./podfix.sh sync --config config.server.toml --podcast argos-actueel
./podfix.sh serve --config config.server.toml
```

Open [the local show library](http://localhost:8080/) on the same machine and sign in with the credentials from your config. Open the show page to play an episode or copy its RSS link. When listening on another device, use a server URL that the device can reach and set `base_url` to that URL before generating the feeds. See [Private nginx hosting](#private-nginx-hosting) for a server setup.

On its first run, `podfix.sh` creates a virtual environment and installs Podfix if needed.

## Configuration

Use `config.server.toml` for machine-specific settings. It includes the show definitions from `config.shared.toml` when copied from the server example. Edit the shared list to choose which shows to process, or use a standalone config for a different list. [Server example](./config.server.example.toml) · [Shared show definitions](./config.shared.toml)

For nginx hosting, set `base_url` and `output_dir` for your server in `config.server.toml`. See the configuration reference for standalone and split configs, feed modes, episode limits, and per-show audio settings. [Configuration reference](./CONFIGURATION.md)

## Usage

The examples use `config.server.toml`. If you keep your config at a different path, pass that path with `--config`.

All commands accept a top-level `--log-level` (default `INFO`, e.g. `DEBUG`, `WARNING`):

```bash
./podfix.sh --log-level DEBUG sync --config config.server.toml
```

Sync new items:

```bash
./podfix.sh sync --config config.server.toml
```

Process every missing episode in the selected feed window for one podcast:

```bash
./podfix.sh sync --config config.server.toml --podcast dai-carter --all-episodes
```

For a full catch-up run on a serialized archive, combine `--all-episodes` with `podcast_mode = "story"` and `max_episodes = "unlimited"` for that show.

Limit a run to one or more shows by repeating `--podcast`:

```bash
./podfix.sh sync --config config.server.toml --podcast dai-carter
./podfix.sh sync --config config.server.toml --podcast dai-carter --podcast alledaagse-vragen
```

Sync and delete stale published files that are no longer referenced by state:

```bash
./podfix.sh sync --config config.server.toml --clean-stale
```

Reprocess previously synced episodes that are still present in their upstream feeds:

```bash
./podfix.sh rebuild --config config.server.toml
```

Rebuild only selected shows (repeatable):

```bash
./podfix.sh rebuild --config config.server.toml --podcast dai-carter
```

`rebuild` re-downloads matching episodes and overwrites their MP3s using the current audio settings. Use `sync` to add new episodes.

Refresh feed, site, artwork, and local URLs without reprocessing audio:

```bash
./podfix.sh refresh --config config.server.toml
```

Refresh selected shows only (repeatable):

```bash
./podfix.sh refresh --config config.server.toml --podcast dai-carter
```

`refresh` re-fetches the selected feed window, refreshes show and episode artwork for already-synced episodes, rewrites the public feed and show pages, refreshes local enclosure URLs from the current config, and skips media download/transcode work.

`rebuild-images` still works as a deprecated alias for `refresh`.

`sync`, `refresh`, `rebuild`, and `rebuild-images` all accept `--clean-stale`. Without it, Podfix only logs warnings for stale published files. With it, Podfix deletes stale published files and prunes empty directories in the affected podcast tree.

If a processed episode disappears from the upstream feed, Podfix keeps it in the published RSS feed and on disk as long as it fits the show's episode limit. Shows with an unlimited limit keep those episodes indefinitely.

Serve the generated feed locally:

```bash
./podfix.sh serve --config config.server.toml --port 8080
```

`podfix serve` keeps feeds and pages behind HTTP Basic Auth. If you do not set credentials in `[http]`, it falls back to `podfix` / `change-me`.

Episode MP3 URLs are exposed on a separate tokenized path based on `media_path_token`. The built-in server keeps feeds and pages behind Basic Auth, serves tokenized MP3 URLs without auth so podcast apps can fetch them directly, and adds `X-Robots-Tag: noindex, nofollow, noarchive, nosnippet` plus `Cache-Control: private` on those MP3 responses.

Then open:

```text
http://localhost:8080/
```

The library lists shows with generated output. Each show has a page under:

```text
http://localhost:8080/<slug>/
```

For podcast apps, use:

```text
http://localhost:8080/<slug>/feed.xml
```

## Follow a show in Apple Podcasts

- **iPhone.** Open the Podfix show page and tap **Add to Apple Podcasts**. In Podcasts, tap **Follow**. If the URL field is empty, return to the show page, tap **Copy RSS Link**, and paste the link into the dialog. To open the dialog manually, go to **Library → ⋯ → Follow a Show by URL** in Podcasts.
- **Mac.** Open the Podfix show page and click **Add to Apple Podcasts**. This copies the RSS link and opens the Podcasts dialog. Press **⌘V** to paste the link, then click **Follow**. If the dialog does not open, click **Copy RSS Link** on the show page, choose **File → Follow a Show by URL** in Podcasts, paste the link, and click **Follow**.

## Private nginx hosting

If you publish the generated files from nginx, keep the podcast area behind authentication so the setup stays personal/private. One simple way is to serve the generated files from a protected path such as `/private/podfix/data/published/`:

```nginx
server {
    listen 80;
    server_name localhost;

    root /usr/share/nginx/html;
    index index.html index.htm;

    # Tokenized MP3 files stay hard to guess, are not gzip-compressed,
    # and tell bots not to index or cache them.
    location ~* ^/private/podfix/data/published/media-change-me/.*\.mp3$ {
        auth_basic off;
        gzip off;
        add_header X-Robots-Tag "noindex, nofollow, noarchive, nosnippet" always;
        add_header Cache-Control "private" always;
        try_files $uri =404;
    }

    # Basic Authentication on anything below /private/
    location /private/ {
        auth_basic "Restricted";
        auth_basic_user_file /etc/nginx/.htpasswd;
        try_files $uri $uri/ =404;
    }

    # Do not serve hidden files (files starting with a .)
    location ~ /\. {
        deny all;
        return 404;
        access_log off;
        log_not_found off;
    }

    # Allow access to everything else (change this if needed)
    location / {
        aio off;
        directio off;
        try_files $uri $uri/ =404;
    }
}
```

The example expects `data/published/` under `/usr/share/nginx/html/private/podfix/` inside nginx. If nginx runs in a container, mount the generated files so they appear at that path. Set `base_url` to the corresponding URL exposed to your devices:

```toml
base_url = "https://example.com/private/podfix/data/published"
```

The `[http]` login in the TOML config applies to `podfix serve`. The nginx example uses its own `.htpasswd` file.

Replace `media-change-me` in the nginx location rule with the `media_path_token` from your Podfix config. The rule lets podcast apps stream MP3s at those URLs. The broader `/private/` rule requires a login for pages and RSS feeds.

## Scheduling synchronization

For scheduled syncs, there is a script you can directly call from your `cron` schedule:

```bash
./run-sync.sh
```

`run-sync.sh` uses `config.server.toml` in the repository and passes `--clean-stale` on every run. Set `CONFIG_FILE` to use a different file:

```bash
CONFIG_FILE=/path/to/config.server.toml ./run-sync.sh
```

## Troubleshooting

- If the feed opens but episodes will not play, check that `base_url` is reachable from the listening device. After changing it, run `refresh` to update the URLs in the generated feeds.
- If an episode is missing, check the sync log for download or FFmpeg errors and review the show’s [mode and episode window](./CONFIGURATION.md#mode-behavior). Use `sync --all-episodes` to catch up within that window.
- If an audio setting changed, use `rebuild` to apply it to previously synced episodes. Use `refresh` for feeds, show pages, artwork, and URLs.
