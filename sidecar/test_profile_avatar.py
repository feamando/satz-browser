#!/usr/bin/env python3
"""v0.43 profile pictures: image pipeline, access rules, lock-screen toggle, bundle merge, delete cleanup.

All images are synthetic and generated in-test with Pillow. Keyring access is isolated
(SATZ_MEMORY_KEYRING=1 and a per-device MemoryKeyring for the bundle tests); every profile lives in a temp dir.
"""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from unittest import mock

os.environ.setdefault("SATZ_MEMORY_KEYRING", "1")

SIDECAR_DIR = Path(__file__).resolve().parent
SGS_ROOT = SIDECAR_DIR.parent.parent / "sgs"
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))
if str(SGS_ROOT) not in sys.path:
    sys.path.insert(0, str(SGS_ROOT))

from PIL import Image, PngImagePlugin  # noqa: E402

import satz_passwords  # noqa: E402
import satz_profile_avatar as av  # noqa: E402
from satz_passwords import AVATAR_FILENAMES, ProfilePasswordManager  # noqa: E402

GPS_MARKER = "SyntheticGpsMarker"


def _jpeg_with_exif(size: tuple[int, int] = (800, 600), orientation: int = 1) -> bytes:
    img = Image.new("RGB", size, (200, 40, 40))
    exif = img.getexif()
    exif[0x010F] = "SyntheticCam"  # Make
    exif[0x0131] = GPS_MARKER  # Software (string tag we can grep for)
    exif[0x0112] = orientation
    gps = exif.get_ifd(0x8825)
    gps[1] = "N"
    gps[2] = (52.0, 31.0, 12.0)
    gps[3] = "E"
    gps[4] = (13.0, 24.0, 18.0)
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif.tobytes(), quality=90)
    return buf.getvalue()


def _png(size: tuple[int, int] = (300, 300), mode: str = "RGB", color: tuple[int, ...] = (10, 120, 200), text: str = "") -> bytes:
    img = Image.new(mode, size, color)
    buf = io.BytesIO()
    info = PngImagePlugin.PngInfo()
    if text:
        info.add_text("Comment", text)
    img.save(buf, "PNG", pnginfo=info)
    return buf.getvalue()


def _three_band_png(w: int = 300, h: int = 100) -> bytes:
    """Left third green, middle third red, right third blue."""
    img = Image.new("RGB", (w, h), (0, 0, 0))
    third = w // 3
    img.paste((0, 200, 0), (0, 0, third, h))
    img.paste((220, 0, 0), (third, 0, 2 * third, h))
    img.paste((0, 0, 220), (2 * third, 0, w, h))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _png_header_with_dims(width: int, height: int) -> bytes:
    """A small valid PNG whose IHDR claims the given dimensions (decompression bomb shape)."""
    raw = _png((40, 40))
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + ihdr_data
    crc = struct.pack(">I", zlib.crc32(chunk) & 0xFFFFFFFF)
    # signature (8) + length (4) + IHDR chunk (4 + 13) + crc (4)
    return raw[:8] + struct.pack(">I", 13) + chunk + crc + raw[33:]


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


class FakeTelemetry:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []

    def record(self, subsystem, event_name, *, ok=True, duration_ms=None, error_code="", metrics=None):
        self.events.append((subsystem, event_name, dict(metrics or {})))
        return {}


class AvatarPipelineTests(unittest.TestCase):
    def _open(self, raw: bytes) -> Image.Image:
        return Image.open(io.BytesIO(raw))

    def test_jpeg_exif_and_gps_are_stripped(self) -> None:
        src = _jpeg_with_exif()
        self.assertIn(GPS_MARKER.encode(), src)
        out = av.process_avatar_image(src)
        for size in (256, 64):
            data = out["images"][size]
            img = self._open(data)
            self.assertEqual(img.format, "WEBP")
            self.assertEqual(img.size, (size, size))
            self.assertEqual(dict(img.getexif()), {})
            for key in ("exif", "xmp", "icc_profile"):
                self.assertNotIn(key, img.info)
            self.assertNotIn(GPS_MARKER.encode(), data)
            self.assertNotIn(b"SyntheticCam", data)
        self.assertEqual(out["source_format"], "jpeg")
        self.assertRegex(out["version"], r"^[0-9a-f]{16}$")

    def test_png_text_chunks_and_icc_are_stripped(self) -> None:
        img = Image.new("RGB", (200, 200), (30, 90, 160))
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", "secret-marker-text")
        from PIL import ImageCms

        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        buf = io.BytesIO()
        img.save(buf, "PNG", pnginfo=info, icc_profile=icc)
        out = av.process_avatar_image(buf.getvalue())
        data = out["images"][256]
        self.assertNotIn(b"secret-marker-text", data)
        self.assertNotIn("icc_profile", self._open(data).info)

    def test_exif_orientation_is_applied(self) -> None:
        # 800x400 landscape with orientation 6 (rotate 90 on display): left half green, right half red.
        img = Image.new("RGB", (800, 400), (0, 200, 0))
        img.paste((220, 0, 0), (400, 0, 800, 400))
        exif = img.getexif()
        exif[0x0112] = 6
        buf = io.BytesIO()
        img.save(buf, "JPEG", exif=exif.tobytes(), quality=95)
        out = self._open(av.process_avatar_image(buf.getvalue())["images"][256]).convert("RGB")
        # After transpose the image is 400x800 portrait: green on top, red at the bottom.
        top = out.getpixel((128, 5))
        bottom = out.getpixel((128, 250))
        self.assertGreater(top[1], top[0])
        self.assertGreater(bottom[0], bottom[1])

    def test_webp_with_alpha_keeps_transparency(self) -> None:
        img = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
        img.paste((255, 0, 0, 255), (30, 30, 90, 90))
        buf = io.BytesIO()
        img.save(buf, "WEBP", lossless=True)
        out = self._open(av.process_avatar_image(buf.getvalue())["images"][256])
        self.assertEqual(out.mode, "RGBA")
        self.assertLess(out.getpixel((2, 2))[3], 20)
        self.assertEqual(av.process_avatar_image(buf.getvalue())["source_format"], "webp")

    def test_center_crop_by_default_and_user_crop(self) -> None:
        raw = _three_band_png()
        centre = self._open(av.process_avatar_image(raw)["images"][256]).convert("RGB")
        r, g, b = centre.getpixel((20, 128))
        self.assertGreater(r, 150)
        self.assertLess(g, 80)
        left = self._open(av.process_avatar_image(raw, {"x": 0, "y": 0, "size": 1})["images"][256]).convert("RGB")
        r, g, b = left.getpixel((20, 128))
        self.assertGreater(g, 150)
        for bad in ({"x": 0.9, "y": 0, "size": 1}, {"x": -0.1, "y": 0, "size": 0.5}, {"x": 0, "y": 0, "size": 0}, "nope", {"x": "a"}):
            with self.assertRaises(av.AvatarError) as ctx:
                av.process_avatar_image(raw, bad)
            self.assertEqual(ctx.exception.reason, "invalid_crop")

    def test_oversize_input_is_rejected(self) -> None:
        big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (av.MAX_AVATAR_INPUT_BYTES + 1)
        with self.assertRaises(av.AvatarError) as ctx:
            av.process_avatar_image(big)
        self.assertEqual(ctx.exception.reason, "too_large")
        with self.assertRaises(av.AvatarError) as ctx:
            av.decode_avatar_payload({"image_b64": "A" * (av.MAX_AVATAR_B64_CHARS + 1)})
        self.assertEqual(ctx.exception.reason, "too_large")

    def test_decompression_bomb_headers_are_rejected_before_decoding(self) -> None:
        for dims in ((30000, 30000), (7000, 7000), (13000, 100)):
            with self.assertRaises(av.AvatarError) as ctx:
                av.process_avatar_image(_png_header_with_dims(*dims))
            self.assertEqual(ctx.exception.reason, "too_many_pixels", dims)

    def test_svg_gif_heic_and_unknown_formats_are_rejected(self) -> None:
        cases = {
            b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"></svg>': "svg_unsupported",
            b"  <svg xmlns='http://www.w3.org/2000/svg' onload='x()'/>": "svg_unsupported",
            b"GIF89a" + b"\x00" * 64: "animated_unsupported",
            b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic": "heic_unsupported",
            b"hello, this is text": "unsupported_format",
            b"MZ\x90\x00": "unsupported_format",
            b"": "empty",
        }
        for raw, reason in cases.items():
            with self.assertRaises(av.AvatarError) as ctx:
                av.process_avatar_image(raw)
            self.assertEqual(ctx.exception.reason, reason, raw[:20])

    def test_animated_png_and_webp_are_rejected(self) -> None:
        frames = [Image.new("RGB", (64, 64), c) for c in ((255, 0, 0), (0, 255, 0))]
        for fmt in ("PNG", "WEBP"):
            buf = io.BytesIO()
            frames[0].save(buf, fmt, save_all=True, append_images=frames[1:], duration=100, loop=0)
            with self.assertRaises(av.AvatarError) as ctx:
                av.process_avatar_image(buf.getvalue())
            self.assertEqual(ctx.exception.reason, "animated_unsupported", fmt)

    def test_tiny_and_truncated_images_are_rejected(self) -> None:
        with self.assertRaises(av.AvatarError) as ctx:
            av.process_avatar_image(_png((16, 16)))
        self.assertEqual(ctx.exception.reason, "too_small")
        with self.assertRaises(av.AvatarError) as ctx:
            av.process_avatar_image(_png((200, 200))[:60])
        self.assertEqual(ctx.exception.reason, "decode_failed")

    def test_content_is_sniffed_not_the_declared_type(self) -> None:
        png = _png((100, 100))
        # Declared as JPEG, decoded as PNG by magic bytes.
        raw = av.decode_avatar_payload({"data_url": "data:image/jpeg;base64," + _b64(png)})
        self.assertEqual(av.process_avatar_image(raw)["source_format"], "png")
        svg = b"<svg xmlns='http://www.w3.org/2000/svg'/>"
        raw = av.decode_avatar_payload({"data_url": "data:image/png;base64," + _b64(svg)})
        with self.assertRaises(av.AvatarError):
            av.process_avatar_image(raw)
        with self.assertRaises(av.AvatarError) as ctx:
            av.decode_avatar_payload({"image_b64": "not base64 !!"})
        self.assertEqual(ctx.exception.reason, "decode_failed")


class AvatarAccessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="satz_test_avatar_"))
        self.pm = ProfilePasswordManager(self.base)
        self.tel = FakeTelemetry()
        self.rt = types.SimpleNamespace(passwords=self.pm, guest_session=False, telemetry=self.tel)
        self.pid_a = self.pm.create_profile("Ada", "123456")["active_profile"]["id"]

    def tearDown(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)

    def _set(self, raw: bytes, **extra):
        return av.handle_post(self.rt, "/profile/avatar", {"image_b64": _b64(raw), **extra})

    def _profile(self, pid: str) -> dict:
        return next(p for p in self.pm.list_profiles()["profiles"] if p["id"] == pid)

    def _tree(self) -> set[str]:
        return {str(p.relative_to(self.base)) for p in self.base.rglob("*") if p.is_file()}

    def test_set_requires_unlocked_non_guest_profile(self) -> None:
        self.pm.lock_profile()
        for route in sorted(av.POST_ROUTES):
            obj, code = av.handle_post(self.rt, route, {"image_b64": _b64(_png()), "show_on_lock_screen": True})
            self.assertEqual((code, obj.get("reason")), (403, "locked"), route)
        self.pm.unlock_profile(self.pid_a, "123456")
        self.rt.guest_session = True
        obj, code = self._set(_png())
        self.assertEqual((code, obj.get("reason")), (403, "guest"))
        self.assertFalse(any((self.base / "profiles" / self.pid_a / n).exists() for n in AVATAR_FILENAMES.values()))

    def test_set_writes_only_inside_the_profile_folder(self) -> None:
        before = self._tree()
        obj, code = self._set(_jpeg_with_exif())
        self.assertEqual(code, 200, obj)
        self.assertTrue(obj["has_avatar"])
        self.assertTrue(obj["data_url"].startswith("data:image/webp;base64,"))
        added = self._tree() - before
        allowed = {
            f"profiles/{self.pid_a}/avatar.webp",
            f"profiles/{self.pid_a}/avatar_64.webp",
        }
        self.assertTrue(added <= allowed, added)
        self.assertEqual(added, allowed)
        if os.name != "nt":
            mode = (self.base / "profiles" / self.pid_a / "avatar.webp").stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)
        for bad in ("../evil", "a/b", "..", "", "x\\y"):
            with self.assertRaises(ValueError):
                av.avatar_paths(self.pm, bad)
        prof = self._profile(self.pid_a)
        self.assertTrue(prof["has_avatar"])
        self.assertEqual(prof["avatar_version"], obj["avatar_version"])
        self.assertTrue(prof["avatar_on_lock_screen"])

    def test_locked_reads_follow_the_lock_screen_option(self) -> None:
        self._set(_png())
        self.pm.lock_profile()
        obj, code = av.handle_get(self.rt, "/profile/avatar", {"profile_id": self.pid_a, "size": "64"})
        self.assertEqual(code, 200)
        self.assertTrue(obj["has_avatar"])
        self.assertEqual(obj["size"], 64)
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(obj["data_url"].split(",", 1)[1]))).size, (64, 64))
        lst, _ = av.handle_get(self.rt, "/profile/avatars", {})
        self.assertIn(self.pid_a, lst["avatars"])

        # Turn the option off: still visible to the unlocked owner, hidden once locked.
        self.pm.unlock_profile(self.pid_a, "123456")
        obj, code = av.handle_post(self.rt, "/profile/avatar/settings", {"show_on_lock_screen": False})
        self.assertEqual(code, 200)
        self.assertTrue(obj["has_avatar"])
        self.assertFalse(obj["show_on_lock_screen"])
        self.assertTrue(self._profile(self.pid_a)["has_avatar"])
        self.pm.lock_profile()
        obj, code = av.handle_get(self.rt, "/profile/avatar", {"profile_id": self.pid_a})
        self.assertEqual(code, 200)
        self.assertFalse(obj["has_avatar"])
        self.assertIsNone(obj["data_url"])
        self.assertIsNone(obj["avatar_version"])
        prof = self._profile(self.pid_a)
        self.assertFalse(prof["has_avatar"])
        self.assertIsNone(prof["avatar_version"])
        self.assertFalse(prof["avatar_on_lock_screen"])
        lst, _ = av.handle_get(self.rt, "/profile/avatars", {})
        self.assertNotIn(self.pid_a, lst["avatars"])

        # Another unlocked profile does not see the hidden picture either.
        pid_b = self.pm.create_profile("Bea", "654321")["active_profile"]["id"]
        obj, _ = av.handle_get(self.rt, "/profile/avatar", {"profile_id": self.pid_a})
        self.assertFalse(obj["has_avatar"])
        self.assertFalse(self._profile(self.pid_a)["has_avatar"])
        obj, _ = av.handle_get(self.rt, "/profile/avatar", {})
        self.assertEqual(obj["profile_id"], pid_b)
        self.assertFalse(obj["has_avatar"])

        # Guest session over an unlocked owner: hidden pictures stay hidden.
        self.pm.unlock_profile(self.pid_a, "123456")
        self.rt.guest_session = True
        obj, _ = av.handle_get(self.rt, "/profile/avatar", {"profile_id": self.pid_a})
        self.assertFalse(obj["has_avatar"])

    def test_get_validation(self) -> None:
        self.pm.lock_profile()
        self.assertEqual(av.handle_get(self.rt, "/profile/avatar", {})[1], 400)
        self.assertEqual(av.handle_get(self.rt, "/profile/avatar", {"profile_id": "nope"})[1], 404)
        self.assertEqual(av.handle_get(self.rt, "/profile/avatar", {"profile_id": "../registry"})[1], 404)
        obj, code = av.handle_get(self.rt, "/profile/avatar", {"profile_id": self.pid_a})
        self.assertEqual((code, obj["has_avatar"]), (200, False))

    def test_remove_leaves_a_tombstone(self) -> None:
        self._set(_png())
        obj, code = av.handle_post(self.rt, "/profile/avatar/delete", {})
        self.assertEqual(code, 200)
        self.assertFalse(obj["has_avatar"])
        pdir = self.base / "profiles" / self.pid_a
        self.assertFalse((pdir / "avatar.webp").exists())
        self.assertFalse((pdir / "avatar_64.webp").exists())
        meta = self.pm.get_profile_avatar_meta(self.pid_a)
        self.assertIsNone(meta["version"])
        self.assertGreater(meta["updated_at"], 0)
        self.assertFalse(self._profile(self.pid_a)["has_avatar"])

    def test_rejections_return_reason_and_count_only_telemetry(self) -> None:
        obj, code = self._set(b"<svg xmlns='http://www.w3.org/2000/svg'/>")
        self.assertEqual((code, obj["reason"]), (400, "svg_unsupported"))
        obj, code = av.handle_post(self.rt, "/profile/avatar", {"image_b64": "A" * (av.MAX_AVATAR_B64_CHARS + 8)})
        self.assertEqual((code, obj["reason"]), (413, "too_large"))
        self._set(_png())
        av.handle_post(self.rt, "/profile/avatar/settings", {"show_on_lock_screen": False})
        av.handle_post(self.rt, "/profile/avatar/delete", {})
        self.assertEqual(av.handle_post(self.rt, "/profile/avatar/settings", {"show_on_lock_screen": "yes"})[1], 400)
        names = [e[1] for e in self.tel.events]
        self.assertEqual(names, ["avatar_rejected", "avatar_rejected", "avatar_set", "avatar_lock_screen_toggled", "avatar_removed"])
        allowed_keys = {"reason", "source_format", "show"}
        for subsystem, _name, metrics in self.tel.events:
            self.assertEqual(subsystem, "profile_avatar")
            self.assertTrue(set(metrics) <= allowed_keys, metrics)
            self.assertNotIn(self.pid_a, json.dumps(metrics))

    def test_delete_profile_removes_the_picture(self) -> None:
        self._set(_png())
        pdir = self.base / "profiles" / self.pid_a
        self.assertTrue((pdir / "avatar.webp").is_file())
        res = self.pm.delete_profile(self.pid_a, "123456")
        self.assertTrue(res["deleted_data_removed"])
        self.assertFalse(pdir.exists())

    def test_bundle_entry_merge_newest_wins(self) -> None:
        other = ProfilePasswordManager(self.base / "other")
        try:
            pid_o = other.create_profile("Ada copy", "123456")["active_profile"]["id"]
            self._set(_png(color=(255, 0, 0)), show_on_lock_screen=False)
            entry = av.export_avatar_for_bundle(self.pm, self.pid_a)
            self.assertTrue(entry["image_b64"])
            self.assertFalse(entry["show_on_lock_screen"])
            # Fresh target: picture and setting arrive.
            self.assertEqual(av.merge_avatar_from_bundle(other, pid_o, entry), "set")
            meta_o = other.get_profile_avatar_meta(pid_o)
            self.assertTrue(meta_o["version"])
            self.assertFalse(meta_o["show_on_lock_screen"])
            # The same (older or equal) entry again: local wins.
            self.assertEqual(av.merge_avatar_from_bundle(other, pid_o, entry), "kept_local")
            # A newer removal beats the older photo.
            tomb = {**entry, "image_b64": None, "updated_at": entry["updated_at"] + 10}
            self.assertEqual(av.merge_avatar_from_bundle(other, pid_o, tomb), "removed")
            self.assertFalse((other.profiles_dir / pid_o / "avatar.webp").exists())
            # Untrusted bundle bytes go through the pipeline: an SVG in a bundle is ignored.
            evil = {"image_b64": _b64(b"<svg xmlns='http://www.w3.org/2000/svg'/>"), "updated_at": entry["updated_at"] + 20}
            self.assertEqual(av.merge_avatar_from_bundle(other, pid_o, evil), "none")
            self.assertEqual(av.merge_avatar_from_bundle(other, pid_o, "garbage"), "none")
            # Timestamps from the future are clamped to now, so they cannot pin a picture forever.
            future = {**entry, "updated_at": 4_000_000_000.0}
            self.assertEqual(av.merge_avatar_from_bundle(other, pid_o, future), "set")
            self.assertLess(other.get_profile_avatar_meta(pid_o)["updated_at"], 4_000_000_000.0)
        finally:
            shutil.rmtree(self.base / "other", ignore_errors=True)


class MemoryKeyring:
    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, user: str) -> str | None:
        return self._data.get((service, user))

    def set_password(self, service: str, user: str, val: str) -> None:
        self._data[(service, user)] = val

    def delete_password(self, service: str, user: str) -> None:
        self._data.pop((service, user), None)


class AvatarRuntimeTests(unittest.TestCase):
    """Real runtime: HTTP routes and a `.satzprofile` round-trip."""

    PASSPHRASE = "Correct-Horse-Battery-2026!"

    def setUp(self) -> None:
        self.temp_a = Path(tempfile.mkdtemp(prefix="satz_test_avatar_a_"))
        self.temp_b = Path(tempfile.mkdtemp(prefix="satz_test_avatar_b_"))
        self.kr_a = MemoryKeyring()
        self.kr_b = MemoryKeyring()

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_a, ignore_errors=True)
        shutil.rmtree(self.temp_b, ignore_errors=True)

    def _new_runtime(self, base_dir: Path):
        from satz_models import SatzSidecarRuntime

        rt = SatzSidecarRuntime(sgs_root=SGS_ROOT, store_path=base_dir / "planck_store.sqlite")
        rt.mail.pipeline.stop_worker()
        rt.stop_news_sync_worker()
        return rt

    def _req(self, port: int, path: str, body: dict | None = None, token: str = "tok-a"):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Satz-Token": token},
            method="GET" if body is None else "POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8") or "{}")

    def test_http_routes_and_bundle_round_trip(self) -> None:
        from satz_models import make_sidecar_server
        from satz_profile_bundle import export_profile_bundle, import_profile_bundle

        with mock.patch.object(satz_passwords, "keyring", self.kr_a):
            rt_a = self._new_runtime(self.temp_a)
            srv = make_sidecar_server(rt_a, host="127.0.0.1", port=0, auth_token="tok-a")
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                port = srv.server_address[1]
                pid = rt_a.passwords.create_profile("Ada", "123456")["active_profile"]["id"]
                code, obj = self._req(port, "/profile/avatar", {"data_url": "data:image/jpeg;base64," + _b64(_jpeg_with_exif())})
                self.assertEqual(code, 200, obj)
                self.assertTrue(obj["has_avatar"])
                self.assertTrue(obj["profiles"]["active_profile"]["has_avatar"])
                code, status = self._req(port, "/profile/status")
                self.assertEqual(status["active_profile"]["avatar_version"], obj["avatar_version"])
                code, obj = self._req(port, "/profile/avatar/settings", {"show_on_lock_screen": False})
                self.assertEqual(code, 200)
                rt_a.passwords.lock_profile()
                code, obj = self._req(port, f"/profile/avatar?profile_id={pid}")
                self.assertEqual((code, obj["has_avatar"]), (200, False))
                code, obj = self._req(port, "/profile/avatar", {"image_b64": _b64(_png())})
                self.assertEqual((code, obj.get("reason")), (403, "locked"))
                # Unauthenticated reads are refused like every other route.
                code, _ = self._req(port, f"/profile/avatar?profile_id={pid}", token="wrong")
                self.assertEqual(code, 401)

                rt_a.passwords.unlock_profile(pid, "123456")
                exported = export_profile_bundle(rt_a, pin="123456", passphrase=self.PASSPHRASE)
                bundle_bytes = base64.b64decode(exported["bundle_b64"])
            finally:
                srv.shutdown()
                srv.server_close()
                rt_a.close()

        with mock.patch.object(satz_passwords, "keyring", self.kr_b):
            rt_b = self._new_runtime(self.temp_b)
            try:
                res = import_profile_bundle(rt_b, bundle_bytes, self.PASSPHRASE, local_pin="123456")
                self.assertEqual(res["import_action"], "create")
                self.assertEqual(res["avatar_action"], "set")
                pid_b = res["imported_profile_id"]
                meta = rt_b.passwords.get_profile_avatar_meta(pid_b)
                self.assertTrue(meta["version"])
                self.assertFalse(meta["show_on_lock_screen"])
                with Image.open(rt_b.passwords.profiles_dir / pid_b / "avatar.webp") as img:
                    self.assertEqual((img.format, img.size), ("WEBP", (256, 256)))
                    self.assertEqual(dict(img.getexif()), {})
            finally:
                rt_b.close()


if __name__ == "__main__":
    unittest.main()
