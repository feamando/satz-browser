"""G6 Provider-agnostic guard test: fails if any shopping module outside data/ or fixtures contains merchant names or domains."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent

_FORBIDDEN_MERCHANT_LITERALS = re.compile(
    r"\b(?:zalando|asos|amazon|ebay|etsy|ikea|otto|walmart|shopify|aliexpress|temu|shein|decathlon|"
    r"mediamarkt|geizhals|cyberport|notebooksbilliger|uniqlo|rewe|hellofresh|wolt|instacart|"
    r"williams-sonoma|lids\.com|hats\.com|villagehatshop)\b|google\.[a-z.]+/shopping",
    re.IGNORECASE,
)


class TestShopAgnosticG6(unittest.TestCase):
    def test_zero_merchant_literals_in_shopping_and_artifact_code(self) -> None:
        files_to_scan: list[Path] = [
            SIDECAR_DIR / "satz_artifacts.py",
            SIDECAR_DIR / "satz_tools" / "chat_intent.py",
            SIDECAR_DIR / "satz_tools" / "shop_m0_spike.py",
            SIDECAR_DIR / "satz_tools" / "shop_discovery.py",
            SIDECAR_DIR / "satz_tools" / "shop_capture.py",
            SIDECAR_DIR / "satz_tools" / "shop_merge.py",
            SIDECAR_DIR / "satz_tools" / "answer_artifacts.py",
            SIDECAR_DIR / "satz_tools" / "compare_artifacts.py",
            SIDECAR_DIR / "satz_tools" / "locate_places.py",
            SIDECAR_DIR / "satz_tools" / "shop_locate_tools.py",
            SIDECAR_DIR / "satz_tools" / "artifact_telemetry.py",
            REPO_ROOT / "src-tauri" / "src" / "shop_capture.js",
        ]
        art_ts_dir = REPO_ROOT / "src" / "chat_artifacts"
        if art_ts_dir.is_dir():
            files_to_scan.extend(sorted(art_ts_dir.glob("*.ts")))

        # Also dynamically enforce that NO domain listed inside sidecar/satz_tools/data/shop_seeds.json appears in code!
        seed_path = SIDECAR_DIR / "satz_tools" / "data" / "shop_seeds.json"
        seed_tokens: set[str] = set()
        if seed_path.is_file():
            raw = json.loads(seed_path.read_text(encoding="utf-8"))
            for sd in raw.get("seeds") or []:
                dom = str(sd.get("domain") or "").strip().lower()
                if dom:
                    seed_tokens.add(dom)
                slug = str(sd.get("slug") or "").strip().lower().split("_")[0]
                if len(slug) >= 4:
                    seed_tokens.add(slug)

        for fpath in files_to_scan:
            self.assertTrue(fpath.is_file(), f"Missing expected module: {fpath}")
            txt = fpath.read_text(encoding="utf-8")
            m = _FORBIDDEN_MERCHANT_LITERALS.search(txt)
            self.assertIsNone(
                m,
                f"G6 violation: merchant literal '{m.group(0) if m else ''}' found outside data/ in {fpath}",
            )
            low_txt = txt.lower()
            for tok in sorted(seed_tokens):
                if re.search(r"\b" + re.escape(tok) + r"\b", low_txt):
                    self.fail(f"G6 violation: seed token '{tok}' hardcoded in {fpath}")


if __name__ == "__main__":
    unittest.main()
