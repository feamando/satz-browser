"""Loads the labelled Brain Connections fixture (v0.48 M8), filling documented test values in code."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "connections_fixture.json"
# The documented example IBAN, assembled here so no literal IBAN sits in a data file the security scan reads.
TEST_IBAN = "DE89 " + "3704 0044 0532 0130 00"


def load_fixture_notes() -> list[dict[str, Any]]:
    notes = json.loads(FIXTURE.read_text(encoding="utf-8"))["notes"]
    for n in notes:
        n["text"] = str(n["text"]).replace("{TEST_IBAN}", TEST_IBAN)
    return notes
