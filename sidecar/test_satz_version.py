#!/usr/bin/env python3
"""v0.46 E1: one source of truth for the app version (env -> package.json -> fallback constant)."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parent
REPO_ROOT = SIDECAR_DIR.parent
for _p in (SIDECAR_DIR, REPO_ROOT / "scripts", REPO_ROOT / "dev" / "agents" / "hooks"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import satz_version  # noqa: E402
from satz_version import SATZ_FALLBACK_VERSION, resolve_app_version  # noqa: E402


def _write_pkg(root: Path, version: str, name: str = "satz-browser") -> Path:
    path = root / "package.json"
    path.write_text(json.dumps({"name": name, "version": version}), encoding="utf-8")
    return path


class TestResolveAppVersion(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_version_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_env_wins_over_package_json_and_constant(self) -> None:
        pkg = _write_pkg(self.tmp, "1.2.3")
        self.assertEqual(resolve_app_version({"SATZ_APP_VERSION": "0.7.11"}, pkg), "0.7.11")
        self.assertEqual(resolve_app_version({"SATZ_APP_VERSION": "v0.7.11"}, pkg), "0.7.11")

    def test_package_json_used_when_env_missing_or_invalid(self) -> None:
        pkg = _write_pkg(self.tmp, "1.2.3")
        self.assertEqual(resolve_app_version({}, pkg), "1.2.3")
        self.assertEqual(resolve_app_version({"SATZ_APP_VERSION": "  "}, pkg), "1.2.3")
        self.assertEqual(resolve_app_version({"SATZ_APP_VERSION": "garbage"}, pkg), "1.2.3")

    def test_constant_when_no_env_and_no_package_json(self) -> None:
        self.assertEqual(resolve_app_version({}, self.tmp / "missing.json"), SATZ_FALLBACK_VERSION)
        other = _write_pkg(self.tmp, "9.9.9", name="some-other-project")
        self.assertEqual(resolve_app_version({}, other), SATZ_FALLBACK_VERSION)

    def test_constant_matches_repo_package_json(self) -> None:
        pkg_version = json.loads((REPO_ROOT / "package.json").read_text(encoding="utf-8"))["version"]
        self.assertEqual(SATZ_FALLBACK_VERSION, pkg_version)
        self.assertNotEqual(SATZ_FALLBACK_VERSION, "0.5.0")

    def test_default_reads_process_env(self) -> None:
        with mock.patch.dict("os.environ", {"SATZ_APP_VERSION": "3.4.5"}):
            self.assertEqual(resolve_app_version(), "3.4.5")


class TestTelemetryUsesResolver(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_version_tel_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_default_app_version_and_prefs_follow_env(self) -> None:
        from satz_telemetry import SatzTelemetryManager

        with mock.patch.dict("os.environ", {"SATZ_APP_VERSION": "0.7.42"}):
            mgr = SatzTelemetryManager(self.tmp)
        self.assertEqual(mgr.app_version, "0.7.42")
        self.assertEqual(mgr.get_app_preferences()["app_version"], "0.7.42")
        mgr.record("app", "test_event")
        batch = mgr.export_pending_batch(limit=5)
        self.assertEqual(batch["app_version"], "0.7.42")
        self.assertTrue(batch["events"])
        for row in batch["events"]:
            self.assertEqual(row.get("app_version"), "0.7.42")

    def test_stale_instance_meta_version_is_replaced(self) -> None:
        from satz_telemetry import SatzTelemetryManager

        SatzTelemetryManager(self.tmp, app_version="0.5.0")
        mgr = SatzTelemetryManager(self.tmp, app_version="0.7.10")
        self.assertEqual(mgr.get_instance_meta()["app_version"], "0.7.10")
        self.assertEqual(mgr.get_app_preferences()["app_version"], "0.7.10")

    def test_settings_updates_tool_reports_resolved_version(self) -> None:
        from satz_telemetry import SatzTelemetryManager
        from satz_tools.settings_app import settings_manage_app_updates

        class _Rt:
            telemetry = SatzTelemetryManager(self.tmp, app_version="0.7.10")

        fn = getattr(settings_manage_app_updates, "__wrapped__", settings_manage_app_updates)
        res = fn(_Rt(), None, action="status")
        self.assertEqual(res["model_payload"]["app_version"], "0.7.10")
        self.assertEqual(res["ui_cards"][0]["data"]["app_version"], "0.7.10")


class TestReleaseParityGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satz_version_parity_"))
        (self.tmp / "src-tauri").mkdir()
        (self.tmp / "sidecar").mkdir()
        _write_pkg(self.tmp, "0.7.10")
        (self.tmp / "src-tauri" / "tauri.conf.json").write_text(json.dumps({"version": "0.7.10"}), encoding="utf-8")
        (self.tmp / "src-tauri" / "Cargo.toml").write_text('[package]\nversion = "0.7.10"\n', encoding="utf-8")
        shutil.copy(Path(satz_version.__file__), self.tmp / "sidecar" / "satz_version.py")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _set_constant(self, version: str) -> None:
        import release_version

        release_version.write_sidecar_fallback_version(version, self.tmp / "sidecar" / "satz_version.py")

    def test_parity_passes_when_constant_matches(self) -> None:
        import pre_commit_dev_sync

        self._set_constant("0.7.10")
        self.assertEqual(pre_commit_dev_sync.check_version_parity(self.tmp), "0.7.10")

    def test_parity_fails_when_sidecar_constant_differs(self) -> None:
        import pre_commit_dev_sync

        self._set_constant("0.5.0")
        with self.assertRaises(AssertionError) as ctx:
            pre_commit_dev_sync.check_version_parity(self.tmp)
        self.assertIn("SATZ_FALLBACK_VERSION", str(ctx.exception))

    def test_bump_helper_rewrites_constant(self) -> None:
        import pre_commit_dev_sync

        self._set_constant("0.7.11")
        self.assertEqual(pre_commit_dev_sync.read_sidecar_fallback_version(self.tmp), "0.7.11")
        text = (self.tmp / "sidecar" / "satz_version.py").read_text(encoding="utf-8")
        self.assertIn('SATZ_FALLBACK_VERSION = "0.7.11"', text)

    def test_ci_preflight_reports_sidecar_mismatch(self) -> None:
        import release_version

        self._set_constant("0.5.0")
        versions = release_version.read_versions_for_root(self.tmp)
        self.assertEqual(versions["sidecar_fallback"], "0.5.0")
        with self.assertRaises(AssertionError) as ctx:
            release_version.run_ci_preflight(repo_root=self.tmp)
        self.assertIn("SATZ_FALLBACK_VERSION", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
