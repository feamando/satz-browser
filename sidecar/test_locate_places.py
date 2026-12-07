"""Unit tests for M6 place_list artifact builder and locate stream_chat hook."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")
os.environ.setdefault("SATZ_DISABLE_AUTO_NEWS_SYNC", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_models import SatzSidecarRuntime  # noqa: E402
from satz_tools.locate_places import lookup_places_and_build_artifact  # noqa: E402


class TestLocatePlacesM6(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="satz_locate_")
        self._dir = Path(self._tmp.name)
        self.rt = SatzSidecarRuntime(
            sgs_root=self._dir / "no_sgs",
            store_path=self._dir / "store.sqlite",
        )

    def tearDown(self) -> None:
        self.rt.close()
        self._tmp.cleanup()

    def test_place_list_includes_distance_only_with_given_location_and_uses_maps_provider(self) -> None:
        from satz_web_harness import WebSearchSessionHarness

        def fake_driver(_self, drv: str, q: str, _key: str, _lim: int) -> list[dict]:
            if q == "Zurich":
                return [{"url": "https://www.openstreetmap.org/node/1", "title": "Zurich", "domain": "openstreetmap.org", "snippet": "Zurich (lat 47.3769, lon 8.5417)"}]
            return [
                {
                    "url": "https://www.openstreetmap.org/node/99",
                    "title": "Alpine Gear Shop, Bahnhofstrasse 10, Zurich",
                    "domain": "openstreetmap.org",
                    "snippet": "Bahnhofstrasse 10 (lat 47.3720, lon 8.5380) Open until 19:00 Rated 4.7/5",
                }
            ]

        with mock.patch.object(WebSearchSessionHarness, "_run_search_api_driver", fake_driver), mock.patch.object(
            self.rt.web, "search", return_value=[]
        ):
            # 1. With explicit given location -> computes distance + open_now + rating + Open in Maps
            res_loc = lookup_places_and_build_artifact(
                self.rt,
                intent_analysis={
                    "intent": "locate",
                    "readiness": "ready",
                    "search_query": "hiking boots in Zurich",
                    "slots": {"location": "Zurich"},
                },
            )
            self.assertTrue(res_loc["ok"])
            art = res_loc["artifact"]
            assert art is not None
            self.assertEqual(art["type"], "place_list")
            self.assertFalse(art["data"]["embed_map_tiles"])
            it = art["data"]["items"][0]
            self.assertEqual(it["name"], "Alpine Gear Shop")
            self.assertTrue(it["distance_text"].endswith(("m", "km")))
            self.assertIn("19:00", it["open_now"])
            self.assertEqual(it["rating"], 4.7)
            self.assertEqual(it["rating_source"], "openstreetmap.org")
            self.assertIn("openstreetmap.org", it["maps_url"])

            # 2. Without given location -> distance MUST be empty!
            res_noloc = lookup_places_and_build_artifact(
                self.rt,
                intent_analysis={
                    "intent": "locate",
                    "readiness": "ready_with_assumptions",
                    "search_query": "hiking boots",
                    "slots": {"location": ""},
                },
            )
            self.assertEqual(res_noloc["artifact"]["data"]["items"][0]["distance_text"], "")


if __name__ == "__main__":
    unittest.main()
