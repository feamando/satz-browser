#!/usr/bin/env python3
"""
v0.48 Brain privacy tests for `satz_brain_sensitivity` (plan v2 section 2.6).

All values are SYNTHETIC: documented test IBANs and cards, ICAO specimen MRZ lines and
made-up passport tokens. Never real personal data.
"""

from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from satz_brain_sensitivity import (  # noqa: E402
    SensitivityResult,
    detect_sensitive,
    is_low_information,
)

PASSPORT_NOTE = (
    "Passport numbers\n"
    "C01X00T47\n"
    "X1234567\n"
    "L09876543\n"
    "M55512345\n"
    "K7654321\n"
    "P00112233\n"
)

# Built by concatenation so repo secret scanners do not flag this test fixture.
FAKE_KEY_HEADER = "-----BEGIN " + "OPENSSH " + "PRIVATE KEY-----"


class SensitivityPositiveTests(unittest.TestCase):
    def assertReason(self, text: str, code: str, secret_bits: tuple[str, ...] = ()) -> SensitivityResult:
        res = detect_sensitive(text)
        self.assertTrue(res.sensitive, f"expected {code}")
        self.assertIn(code, res.reasons)
        self.assertEqual(list(res.reasons), sorted(set(res.reasons)))
        for bit in secret_bits:
            self.assertNotIn(bit, repr(res))
            self.assertNotIn(bit, str(res))
        return res

    def test_passport_numbers_note_en(self) -> None:
        self.assertReason(PASSPORT_NOTE, "passport", ("C01X00T47", "1234567", "0987"))

    def test_passport_inline_separators(self) -> None:
        self.assertReason("Passport No.: X1234567 (expires 2031)", "passport", ("1234567",))
        self.assertReason("passport # C01X00T47", "passport", ("C01X00T47",))

    def test_reisepass_de(self) -> None:
        self.assertReason(
            "Reisepass Nr.: C01X00T47, gültig bis 01.02.2030", "passport", ("C01X00T47",)
        )

    def test_passport_ru(self) -> None:
        self.assertReason("Паспорт РФ: серия 45 00 номер 123456", "passport", ("123456",))
        self.assertReason("паспорт 4500 123456", "passport", ("4500",))

    def test_other_language_passport_keywords(self) -> None:
        for text in (
            "Pasaporte: X1234567",
            "Numéro de passeport : C01X00T47",
            "Passaporto n. X1234567",
            "Paspoortnummer: C01X00T47",
            "Passaporte nº X1234567",
        ):
            with self.subTest(text=text):
                self.assertReason(text, "passport", ("1234567", "C01X00T47"))

    def test_mrz_line(self) -> None:
        mrz = (
            "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<\n"
            "L898902C36UTO7408122F1204159ZE184226B<<<<<10\n"
        )
        self.assertReason(mrz, "mrz", ("ERIKSSON", "L898902"))

    def test_es_dni_valid_letter(self) -> None:
        self.assertReason("12345678Z", "national_id", ("12345678",))

    def test_national_and_tax_id_with_keyword(self) -> None:
        self.assertReason("SSN: 123-45-6789", "national_id", ("6789",))
        self.assertReason("Personalausweis: L01X00T47", "national_id", ("L01X00T47",))
        self.assertReason("Steuer-ID: 12 345 678 901", "tax_id", ("678",))
        self.assertReason("Codice fiscale RSSMRA85T10A562S", "tax_id", ("RSSMRA85",))
        self.assertReason("ИНН 500100732259", "tax_id", ("500100732259",))

    def test_labelled_passwords_multilingual(self) -> None:
        for text in (
            "Password: Tr0ub4dor&3",
            "Passwort: Sommer2026!",
            "Kennwort = Wolke-99x",
            "Пароль: qwerty2026",
            "Contraseña: Gato-Azul-77",
            "Mot de passe = Soleil#2026",
            "wachtwoord: fiets1234",
            "senha: abacaxi99",
            "WiFi pwd: guest-4455",
            "PIN: 4821",
        ):
            with self.subTest(text=text):
                self.assertReason(text, "password", ("2026", "4821", "1234", "Tr0ub"))

    def test_api_key_from_scrubber_patterns(self) -> None:
        self.assertReason("aws key AKIAIOSFODNN7EXAMPLE in config", "secret", ("AKIAIOSFODNN7",))
        self.assertReason("token sk-proj-FAKEexampleKEY0000000000 stored", "secret", ("FAKEexample",))
        self.assertReason(FAKE_KEY_HEADER + "\nfake\n", "secret")

    def test_iban_without_keyword(self) -> None:
        self.assertReason("Send it to DE89 3704 0044 0532 0130 00 please.", "iban", ("3704",))
        self.assertReason("GB82 WEST 1234 5698 7654 32", "iban", ("5698",))
        self.assertReason("DE89370400440532013000", "iban", ("370400",))

    def test_card_with_keyword_or_grouping(self) -> None:
        self.assertReason("Visa card 5555555555554444 exp 12/29", "payment_card", ("5555",))
        self.assertReason("Kreditkarte: 4111111111111111", "payment_card", ("4111",))
        self.assertReason("4111 1111 1111 1111", "payment_card", ("4111",))

    def test_health_topic(self) -> None:
        res = self.assertReason("Lab results came back, new medication dosage next week.", "topic_health")
        self.assertEqual(res.reasons, ("topic_health",))

    def test_offset_changing_lowercase_falls_back(self) -> None:
        # "İ".lower() is two code points, so the IGNORECASE fallback path runs.
        text = "İstanbul trip. Passport No.: X1234567. Password: Sommer2026!"
        res = self.assertReason(text, "passport", ("1234567",))
        self.assertIn("password", res.reasons)

    def test_health_topic_behind_banking_topic(self) -> None:
        text = "Prepare the tax return documents.\nAsk about the biopsy on Friday."
        self.assertReason(text, "topic_health")


class SensitivityNegativeTests(unittest.TestCase):
    NEGATIVES = {
        "amazon_order": "Amazon order 302-1234567-1234567 arrives Tuesday.",
        "ups_tracking": "UPS tracking 1Z999AA10123456784 out for delivery.",
        "bare_luhn_run": "Reference 4012888888881881 for the refund.",
        "bare_luhn_run_mc": "Order id 5555555555554444 shipped.",
        "phones": "Call +49 30 1234567 or +1 (555) 010-9999 or 030 123456.",
        "iso_dates": "Kickoff 2026-12-28, review 2027-01-15T10:00:00Z, due 20270301.",
        "isbn": "Reading ISBN 978-3-16-148410-0 and ISBN 9780306406157.",
        "invalid_iban": "IBAN DE89 3704 0044 0532 0130 01 looks wrong.",
        "movie_list": "Movies to Watch: Dune, Arrival, Heat",
        "recipe": (
            "Pancakes: 200 g flour, 2 eggs, 300 ml milk, 1 tbsp sugar. "
            "Whisk, rest 10 minutes, fry 2 minutes per side at 180 C."
        ),
        "renew_passport": "Meeting notes: remember to renew passport before the trip in March 2027.",
        "passport_appointment": "Passport appointment 2027-05-01 at 10:30, call +49 30 1234567.",
        "ssn_shape_no_keyword": "Ticket 123-45-6789 closed.",
        "dni_bad_letter": "Code 12345678A",
        "bearer_prose": "He was the bearer of bad news yesterday.",
        "password_mention": "Remember to change the password tomorrow.",
        "pin_on_board": "Pin the card to the board.",
        "card_word_no_number": "Buy a birthday card and a gift card.",
        "nie_german": "Ich war nie 2026 in Berlin.",
    }

    def test_negatives_not_sensitive(self) -> None:
        for name, text in self.NEGATIVES.items():
            with self.subTest(name=name):
                res = detect_sensitive(text)
                self.assertFalse(res.sensitive, f"{name}: {res.reasons}")
                self.assertEqual(res.reasons, ())

    def test_empty(self) -> None:
        self.assertEqual(detect_sensitive(""), SensitivityResult(False, ()))
        self.assertFalse(detect_sensitive(None).sensitive)  # type: ignore[arg-type]


class SensitivityResultShapeTests(unittest.TestCase):
    def test_frozen_and_codes_only(self) -> None:
        res = detect_sensitive(PASSPORT_NOTE + "\nDE89 3704 0044 0532 0130 00\n4111 1111 1111 1111")
        self.assertIn("passport", res.reasons)
        self.assertIn("iban", res.reasons)
        self.assertIn("payment_card", res.reasons)
        with self.assertRaises(Exception):
            res.sensitive = False  # type: ignore[misc]
        blob = repr(res) + str(res)
        for bit in ("C01X00T47", "1234567", "3704", "4111", "0532"):
            self.assertNotIn(bit, blob)
        self.assertTrue(all(code.replace("_", "").isalpha() for code in res.reasons))

    def test_max_chars_cap(self) -> None:
        text = ("Notes about the garden. " * 50) + "DE89 3704 0044 0532 0130 00"
        self.assertTrue(detect_sensitive(text).sensitive)
        self.assertFalse(detect_sensitive(text, max_chars=200).sensitive)


class LowInformationTests(unittest.TestCase):
    def test_passport_note_is_low_information(self) -> None:
        self.assertTrue(is_low_information(PASSPORT_NOTE))

    def test_short_and_numeric(self) -> None:
        self.assertTrue(is_low_information(""))
        self.assertTrue(is_low_information("Hi there"))
        self.assertTrue(is_low_information("2026-12-28 10:00 4821 9934 1122 5566 7788"))

    def test_prose_is_not_low_information(self) -> None:
        self.assertFalse(is_low_information("We planned the trip to Lisbon and booked a small hotel near the river."))
        self.assertFalse(is_low_information("Мы обсудили план поездки и забронировали небольшую гостиницу у реки."))
        self.assertFalse(is_low_information("我们讨论了旅行计划，并在河边预订了一家小旅馆，明天出发去看看风景。"))


class SensitivityTimingTests(unittest.TestCase):
    def test_ten_kb_under_budget(self) -> None:
        block = (
            "Weekly sync: shipped the notes search, order 302-1234567-1234567 arrived, "
            "call +49 30 1234567 on 2026-12-28. Movies to Watch: Dune, Arrival, Heat. "
            "Renew passport soon. Card for grandma. Pin the plan to the board. "
            "Мы обсудили план поездки. 我们讨论了旅行计划。 Tracking 1Z999AA10123456784.\n"
        )
        text = (block * (10240 // len(block) + 1))[:10240]
        detect_sensitive(text)  # warm up
        runs = 20
        t0 = time.perf_counter()
        for _ in range(runs):
            res = detect_sensitive(text)
        avg_ms = (time.perf_counter() - t0) * 1000.0 / runs
        self.assertFalse(res.sensitive, res.reasons)
        self.assertLess(avg_ms, 15.0 * (10.0 if os.environ.get("CI") else 1.0), f"avg {avg_ms:.2f} ms")  # CI runners: pathological guard only
        sys.stderr.write(f"\n[timing] detect_sensitive 10 KB avg {avg_ms:.3f} ms\n")


if __name__ == "__main__":
    unittest.main()
