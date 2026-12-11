"""Unit tests for per-channel research output paths and the analyzer script location."""

from __future__ import annotations

import unittest
from pathlib import Path

import fetch_competitor_scripts
import fetch_competitor_thumbnails
import fetch_competitor_titles
import fetch_competitor_videos
from fetch_competitor_scripts import research_dir


class ResearchPathTests(unittest.TestCase):
    def test_research_dir_is_under_the_niche(self) -> None:
        self.assertEqual(
            research_dir("true-crime", "videos"),
            Path("niches") / "true-crime" / "research" / "videos",
        )

    def test_default_outputs_point_at_default_niche(self) -> None:
        base = Path("niches") / "documentary" / "research"
        self.assertEqual(fetch_competitor_scripts.DEFAULT_OUTPUT_PATH.parent, base / "scripts")
        self.assertEqual(fetch_competitor_thumbnails.DEFAULT_OUTPUT_DIR.parent, base / "thumbnails")
        self.assertEqual(fetch_competitor_titles.DEFAULT_OUTPUT_DIR.parent, base / "titles")

    def test_niche_flag_parses(self) -> None:
        for module in (fetch_competitor_scripts, fetch_competitor_thumbnails, fetch_competitor_titles):
            args = module.build_arg_parser().parse_args(
                ["--url", "https://www.youtube.com/@x", "--niche", "true-crime"]
            )
            self.assertEqual(args.niche, "true-crime")
        args = fetch_competitor_videos.build_arg_parser().parse_args(
            ["https://www.youtube.com/@x", "--niche", "true-crime"]
        )
        self.assertEqual(args.niche, "true-crime")

    def test_analyze_reference_script_exists(self) -> None:
        self.assertTrue(fetch_competitor_videos._ANALYZE_REF_SCRIPT.is_file())


if __name__ == "__main__":
    unittest.main()
