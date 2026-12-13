# Changelog

All notable changes to this project will be documented in this file.

## Unreleased

### Added

- Show pages offer **Add to Apple Podcasts** on iPhone and Mac. On Mac the button copies the feed URL so it can be pasted into the Podcasts dialog.
- `sync --all-episodes` can process every missing episode in the selected feed window.
- Shared configuration now includes Echt Gebeurd, Cocainekoorts, De Zaak XL, and Argos feeds.
- RSS feeds, HTML pages, and state now preserve and backfill Apple episode metadata including season, episode, episode type, and duration.

### Changed

- Show pages now render all published episodes available in state.
- `run-sync.sh` now requests stale published file cleanup during sync.

### Fixed

- Story podcast ordering now honors upstream season and episode metadata for both RSS feeds and HTML pages.

## v0.1.0 - 2026-04-05

### Added

- Multi-podcast support from a single TOML config file.
- Generated library and per-show HTML pages for published feeds.
- Copy-to-clipboard RSS flow for easier podcast app setup.
- Artwork caching and optional badging for published artwork.
- `sync`, `refresh`, `rebuild`, and `serve` CLI commands.
- Tokenized public media paths plus HTTP Basic Auth support for private hosting.

### Changed

- Library and show pages now place search in the hero header.
- Published episode URLs are normalized through state-backed public media paths.
- Library and show pages are regenerated consistently from the current state and feed window.

### Fixed

- Missing published MP3 files are repaired or dropped from state on later runs.
- Missing published artwork files are refreshed from feed data or cleared from stale state.
- Empty-state search messages now show correctly when no podcasts or episodes match.
- Show pages no longer expose a confusing `Open RSS` action; only `Copy RSS Link` remains.
