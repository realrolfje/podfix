from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from podcast_proxy.config import AppConfig, FFMpegConfig, HTTPConfig, PodcastConfig
from podcast_proxy.html import write_library_index, write_podcast_index


class HtmlTests(unittest.TestCase):
    def test_write_podcast_index_renders_all_episode_records(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = PodcastConfig(
                slug="olaf-zit-vast",
                upstream_feed_url="https://example.com/feed.xml",
                episode_title_include=None,
                base_url="https://static.example.com/private/podfix/data/published",
                output_dir=Path(temp_dir),
                keep_original_downloads=False,
                cache_artwork=False,
                badge_artwork=False,
                max_episodes=20,
                podcast_mode="news",
                media_path_token="media-change-me",
                http=HTTPConfig(),
                ffmpeg=FFMpegConfig(),
            )
            config.ensure_directories()
            metadata = {
                "title": "Olaf zit vast",
                "description": "desc",
                "resolved_mode": "news",
            }
            episode_records = [
                {
                    "guid": f"guid-{index}",
                    "title": f"Episode {index}",
                    "description": "desc",
                    "published": f"Thu, {index:02d} Dec 2025 15:47:00 +0100",
                    "enclosure_url": f"https://example.com/{index}.mp3",
                    "enclosure_length": 123,
                    "enclosure_type": "audio/mpeg",
                }
                for index in range(1, 12)
            ]

            destination = write_podcast_index(config, metadata, episode_records)
            html = destination.read_text(encoding="utf-8")

        self.assertEqual(html.count('class="episode"'), 11)
        self.assertIn("Episode 11", html)

    def test_write_podcast_index_renders_episode_and_season_before_date(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = PodcastConfig(
                slug="serial-show",
                upstream_feed_url="https://example.com/feed.xml",
                episode_title_include=None,
                base_url="https://static.example.com/private/podfix/data/published",
                output_dir=Path(temp_dir),
                keep_original_downloads=False,
                cache_artwork=False,
                badge_artwork=False,
                max_episodes=20,
                podcast_mode="story",
                media_path_token="media-change-me",
                http=HTTPConfig(),
                ffmpeg=FFMpegConfig(),
            )
            config.ensure_directories()
            metadata = {
                "title": "Serial Show",
                "description": "desc",
                "resolved_mode": "story",
            }
            episode_records = [
                {
                    "guid": "guid-1",
                    "title": "Episode 1",
                    "description": "desc",
                    "published": "Thu, 11 Dec 2025 15:47:00 +0100",
                    "enclosure_url": "https://example.com/1.mp3",
                    "enclosure_length": 123,
                    "enclosure_type": "audio/mpeg",
                    "season_number": 2,
                    "episode_number": 7,
                }
            ]

            destination = write_podcast_index(config, metadata, episode_records)
            html = destination.read_text(encoding="utf-8")

        self.assertIn('<span class="meta-chip">S2 E7</span>', html)
        self.assertIn(
            '<span class="meta-date">Thu, 11 Dec 2025 15:47:00 +0100</span>',
            html,
        )
        self.assertLess(html.index('meta-chip">S2 E7'), html.index('meta-date">Thu, 11 Dec 2025 15:47:00 +0100'))

    def test_write_podcast_index_renders_inline_audio_and_duration(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = PodcastConfig(
                slug="serial-show",
                upstream_feed_url="https://example.com/feed.xml",
                episode_title_include=None,
                base_url="https://static.example.com/private/podfix/data/published",
                output_dir=Path(temp_dir),
                keep_original_downloads=False,
                cache_artwork=False,
                badge_artwork=False,
                max_episodes=20,
                podcast_mode="story",
                media_path_token="media-change-me",
                http=HTTPConfig(),
                ffmpeg=FFMpegConfig(),
            )
            config.ensure_directories()
            metadata = {
                "title": "Serial Show",
                "description": "desc",
                "resolved_mode": "story",
            }
            episode_records = [
                {
                    "guid": "guid-1",
                    "title": "Episode 1",
                    "description": "desc",
                    "published": "Thu, 11 Dec 2025 15:47:00 +0100",
                    "enclosure_url": "https://example.com/1.mp3",
                    "enclosure_length": 123,
                    "enclosure_type": "audio/mpeg",
                    "duration_seconds": 3723,
                }
            ]

            destination = write_podcast_index(config, metadata, episode_records)
            html = destination.read_text(encoding="utf-8")

        self.assertIn('<span class="meta-duration">1:02:03</span>', html)
        self.assertIn('id="episode-list" data-show="serial-show"', html)
        self.assertIn('class="episode-playback" data-episode="guid-1"', html)
        self.assertIn('class="episode-history" hidden', html)
        self.assertIn(
            '<audio class="episode-player" controls preload="none" '
            'src="https://example.com/1.mp3" aria-label="Audio for Episode 1"></audio>',
            html,
        )

    def test_write_podcast_index_links_to_podfix_blogpost(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config = PodcastConfig(
                slug="serial-show",
                upstream_feed_url="https://example.com/feed.xml",
                episode_title_include=None,
                base_url="https://static.example.com/private/podfix/data/published",
                output_dir=Path(temp_dir),
                keep_original_downloads=False,
                cache_artwork=False,
                badge_artwork=False,
                max_episodes=20,
                podcast_mode="story",
                media_path_token="media-change-me",
                http=HTTPConfig(),
                ffmpeg=FFMpegConfig(),
            )
            config.ensure_directories()

            destination = write_podcast_index(
                config,
                {
                    "title": "Serial Show",
                    "description": "desc",
                    "resolved_mode": "story",
                },
                [],
            )
            html = destination.read_text(encoding="utf-8")

        self.assertIn(
            '<footer class="site-footer">Made with <a href="https://www.rolfje.com/2026/04/01/the-podcast-problem-fixed/">Podfix</a>.</footer>',
            html,
        )

    def test_write_library_index_links_to_podfix_blogpost(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            app_config = AppConfig(
                base_url="https://static.example.com/private/podfix/data/published",
                output_dir=Path(temp_dir),
                http=HTTPConfig(),
                podcasts=[],
            )
            app_config.ensure_directories()

            destination = write_library_index(app_config, [])
            html = destination.read_text(encoding="utf-8")

        self.assertIn(
            '<footer class="site-footer">Made with <a href="https://www.rolfje.com/2026/04/01/the-podcast-problem-fixed/">Podfix</a>.</footer>',
            html,
        )


if __name__ == "__main__":
    unittest.main()
