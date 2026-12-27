"""v0.43 profile pictures (plan `dev/plans/v0.43-profile-pictures/v1.md`, contract `CONTRACT.md`).

A profile picture is a per-profile pair of WebP files next to (never inside) the encrypted vault:

    profiles/<id>/avatar.webp      256 x 256
    profiles/<id>/avatar_64.webp    64 x 64

They live outside `vault.enc` and outside the `:memory:` locked store on purpose, so the lock screen and
the profile switcher can show them before unlock (v1.md D1, a stated privacy trade-off). The registry entry
(`profiles/registry.json`, already readable while locked because it holds the profile name) keeps
`avatar = {version, updated_at, show_on_lock_screen}`. A picture whose profile has
`show_on_lock_screen = false` is served only while that profile is the unlocked active profile.

Every upload is decoded server side with Pillow (formats allowlisted by magic bytes, never by extension),
checked against size, pixel-count (decompression bomb) and animation limits, center- or user-cropped to a
square, resized and re-encoded from raw pixels, so no EXIF, GPS, XMP or ICC metadata survives.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
import time
import warnings
from pathlib import Path
from typing import Any

from satz_passwords import AVATAR_FILENAMES, atomic_write_bytes

MAX_AVATAR_INPUT_BYTES = 10 * 1024 * 1024
#: base64 of MAX_AVATAR_INPUT_BYTES plus room for a `data:image/...;base64,` prefix.
MAX_AVATAR_B64_CHARS = (MAX_AVATAR_INPUT_BYTES + 2) // 3 * 4 + 256
#: Hard cap on decoded pixels (a 10 MB PNG can decode to gigabytes). Checked before any pixel is decoded.
MAX_AVATAR_PIXELS = 40_000_000
MAX_AVATAR_SIDE = 12_000
MIN_AVATAR_SIDE = 32
AVATAR_SIZES: tuple[int, ...] = (256, 64)
AVATAR_MIME = "image/webp"
WEBP_QUALITY = 86
#: Cap for an avatar carried inside a `.satzprofile` bundle (the 256 px WebP is ~10-40 KB).
MAX_BUNDLE_AVATAR_BYTES = 2 * 1024 * 1024

GET_ROUTES = frozenset({"/profile/avatar", "/profile/avatars"})
POST_ROUTES = frozenset({"/profile/avatar", "/profile/avatar/delete", "/profile/avatar/settings"})

#: Rejection reasons returned as `reason` (frontend maps them to `profile.avatar.error_<reason>`).
REJECT_REASONS = frozenset(
    {
        "empty",
        "too_large",
        "unsupported_format",
        "heic_unsupported",
        "svg_unsupported",
        "animated_unsupported",
        "too_many_pixels",
        "too_small",
        "decode_failed",
        "invalid_crop",
    }
)

_SAFE_PROFILE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_DATA_URL_RE = re.compile(r"^data:([a-z0-9.+/-]+)?(;[a-z0-9=._-]+)*;base64,", re.IGNORECASE)


class AvatarError(ValueError):
    """Raised when an image is refused; `reason` is one of REJECT_REASONS."""

    def __init__(self, reason: str, message: str = "") -> None:
        self.reason = reason if reason in REJECT_REASONS else "decode_failed"
        super().__init__(message or self.reason)


# ---------------------------------------------------------------------------
# Image pipeline
# ---------------------------------------------------------------------------


def sniff_avatar_format(raw: bytes) -> str:
    """Returns the Pillow format name for an allowed image, from magic bytes only. Raises AvatarError."""
    if not raw:
        raise AvatarError("empty")
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if raw.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "WEBP"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        raise AvatarError("animated_unsupported", "GIF images are not supported. Use PNG, JPEG or WebP.")
    if len(raw) >= 12 and raw[4:8] == b"ftyp" and raw[8:12] in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1", b"avif"):
        raise AvatarError("heic_unsupported", "HEIC and AVIF images are not supported. Use PNG, JPEG or WebP.")
    head = raw[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith((b"<svg", b"<?xml", b"<!doctype svg")) or b"<svg" in head:
        raise AvatarError("svg_unsupported", "SVG images are not supported. Use PNG, JPEG or WebP.")
    raise AvatarError("unsupported_format", "Unsupported image format. Use PNG, JPEG or WebP.")


def decode_avatar_payload(data: dict[str, Any]) -> bytes:
    """Accepts `{"image_b64": "..."}` or `{"data_url": "data:image/...;base64,..."}` and returns raw bytes."""
    raw_s = str(data.get("data_url") or data.get("image_b64") or "").strip()
    if not raw_s:
        raise AvatarError("empty")
    if len(raw_s) > MAX_AVATAR_B64_CHARS:
        raise AvatarError("too_large", "Image is larger than 10 MB.")
    m = _DATA_URL_RE.match(raw_s)
    if m:
        raw_s = raw_s[m.end():]
    elif raw_s.lower().startswith("data:"):
        raise AvatarError("unsupported_format")
    try:
        raw = base64.b64decode(re.sub(r"\s+", "", raw_s), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AvatarError("decode_failed", "Image data is not valid base64.") from exc
    if not raw:
        raise AvatarError("empty")
    if len(raw) > MAX_AVATAR_INPUT_BYTES:
        raise AvatarError("too_large", "Image is larger than 10 MB.")
    return raw


def _normalize_crop(crop: Any) -> tuple[float, float, float] | None:
    """`{x, y, size}` in 0..1: x/y are the square's top-left as fractions of width/height, size a fraction of min(w, h)."""
    if crop is None:
        return None
    if not isinstance(crop, dict):
        raise AvatarError("invalid_crop")
    try:
        x = float(crop.get("x"))
        y = float(crop.get("y"))
        size = float(crop.get("size"))
    except (TypeError, ValueError) as exc:
        raise AvatarError("invalid_crop") from exc
    vals = (x, y, size)
    if any(v != v or v in (float("inf"), float("-inf")) for v in vals):
        raise AvatarError("invalid_crop")
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and 0.0 < size <= 1.0):
        raise AvatarError("invalid_crop")
    return x, y, size


def _crop_box(w: int, h: int, crop: tuple[float, float, float] | None) -> tuple[int, int, int, int]:
    side_max = min(w, h)
    if crop is None:
        left = (w - side_max) // 2
        top = (h - side_max) // 2
        return left, top, left + side_max, top + side_max
    x, y, size = crop
    side = max(1, int(round(size * side_max)))
    left = int(round(x * w))
    top = int(round(y * h))
    # Allow one pixel of rounding slack, then clamp inside the image.
    if left + side > w + 1 or top + side > h + 1:
        raise AvatarError("invalid_crop")
    left = max(0, min(left, w - side))
    top = max(0, min(top, h - side))
    if side < MIN_AVATAR_SIDE and side_max >= MIN_AVATAR_SIDE:
        raise AvatarError("too_small", "The selected area is too small.")
    return left, top, left + side, top + side


def _to_srgb(img: Any, icc: bytes | None) -> Any:
    """Best-effort conversion of an embedded colour profile to sRGB, so dropping the profile keeps colours."""
    if not icc:
        return img
    try:
        from PIL import ImageCms

        src_prof = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        dst_prof = ImageCms.createProfile("sRGB")
        out_mode = "RGBA" if img.mode == "RGBA" else "RGB"
        converted = ImageCms.profileToProfile(img, src_prof, dst_prof, outputMode=out_mode)
        return converted if converted is not None else img
    except Exception:
        return img


def process_avatar_image(raw: bytes, crop: Any = None) -> dict[str, Any]:
    """
    Validates and normalizes an uploaded image. Returns
    `{"images": {256: webp_bytes, 64: webp_bytes}, "source_format": "png"|"jpeg"|"webp", "version": sha16}`.
    """
    if not raw:
        raise AvatarError("empty")
    if len(raw) > MAX_AVATAR_INPUT_BYTES:
        raise AvatarError("too_large", "Image is larger than 10 MB.")
    pil_fmt = sniff_avatar_format(raw)
    norm_crop = _normalize_crop(crop)

    from PIL import Image, ImageOps

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=[pil_fmt]) as src:
                w, h = src.size
                if w <= 0 or h <= 0 or w > MAX_AVATAR_SIDE or h > MAX_AVATAR_SIDE or w * h > MAX_AVATAR_PIXELS:
                    raise AvatarError("too_many_pixels", "Image dimensions are too large.")
                if min(w, h) < MIN_AVATAR_SIDE:
                    raise AvatarError("too_small", f"Image must be at least {MIN_AVATAR_SIDE} x {MIN_AVATAR_SIDE} pixels.")
                if bool(getattr(src, "is_animated", False)) or int(getattr(src, "n_frames", 1) or 1) > 1:
                    raise AvatarError("animated_unsupported", "Animated images are not supported.")
                if pil_fmt == "JPEG":
                    # Decode large JPEGs at a reduced DCT scale (still >= 1024 px on the short side).
                    src.draft("RGB", (1024, 1024))
                icc = src.info.get("icc_profile") if isinstance(src.info.get("icc_profile"), bytes) else None
                src.load()
                img = ImageOps.exif_transpose(src) or src
                has_alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
                img = img.convert("RGBA" if has_alpha else "RGB")
                img = _to_srgb(img, icc)
    except AvatarError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise AvatarError("too_many_pixels", "Image dimensions are too large.") from exc
    except Exception as exc:
        raise AvatarError("decode_failed", "The image could not be read.") from exc

    box = _crop_box(img.width, img.height, norm_crop)
    square = img.crop(box)
    images: dict[int, bytes] = {}
    for size in AVATAR_SIZES:
        resized = square.resize((size, size), Image.Resampling.LANCZOS, reducing_gap=3.0)
        # Rebuild from raw pixels so no `info` (exif, xmp, icc, comments) can reach the encoder.
        clean = Image.frombytes(resized.mode, resized.size, resized.tobytes())
        buf = io.BytesIO()
        clean.save(buf, format="WEBP", quality=WEBP_QUALITY, method=4)
        images[size] = buf.getvalue()
    version = hashlib.sha256(images[256]).hexdigest()[:16]
    return {"images": images, "source_format": pil_fmt.lower(), "version": version}


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def _is_safe_profile_id(pid: Any) -> bool:
    s = str(pid or "")
    return bool(_SAFE_PROFILE_ID_RE.fullmatch(s)) and ".." not in s


def avatar_paths(pm: Any, profile_id: str) -> dict[int, Path]:
    """Paths of the avatar files for a registered profile id, verified to sit directly in `profiles/<id>/`."""
    if not _is_safe_profile_id(profile_id):
        raise ValueError("Invalid profile id.")
    root = Path(pm.profiles_dir).resolve()
    pdir = (Path(pm.profiles_dir) / profile_id).resolve()
    if pdir.parent != root:
        raise ValueError("Invalid profile directory path.")
    out: dict[int, Path] = {}
    for size, name in AVATAR_FILENAMES.items():
        p = (pdir / name).resolve()
        if p.parent != pdir:
            raise ValueError("Invalid avatar path.")
        out[size] = p
    return out


def _write_avatar_files(pm: Any, profile_id: str, images: dict[int, bytes]) -> None:
    paths = avatar_paths(pm, profile_id)
    # Small variant first, so a reader never sees a new 256 px file next to a stale 64 px one for long.
    for size in sorted(paths):
        atomic_write_bytes(paths[size], images[size], private=True)


def _remove_avatar_files(pm: Any, profile_id: str) -> None:
    for p in avatar_paths(pm, profile_id).values():
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


def read_avatar_bytes(pm: Any, profile_id: str, size: int = 256) -> bytes | None:
    paths = avatar_paths(pm, profile_id)
    p = paths.get(size) or paths[256]
    if not p.is_file():
        return None
    try:
        raw = p.read_bytes()
    except OSError:
        return None
    if not raw or len(raw) > MAX_BUNDLE_AVATAR_BYTES or not (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"):
        return None
    return raw


def store_avatar(pm: Any, profile_id: str, processed: dict[str, Any], *, updated_at: float | None = None, show_on_lock_screen: bool | None = None) -> dict[str, Any]:
    """Writes the processed images and records `avatar` meta in the registry. Returns the new meta."""
    with pm.lock:
        if not pm.has_profile(profile_id):
            raise ValueError("Profile not found.")
        _write_avatar_files(pm, profile_id, processed["images"])
        ts = float(updated_at or time.time())
        updates: dict[str, Any] = {"version": processed["version"], "updated_at": ts}
        if show_on_lock_screen is not None:
            updates["show_on_lock_screen"] = bool(show_on_lock_screen)
            updates["settings_updated_at"] = ts
        return pm.update_profile_avatar_meta(profile_id, updates)


def clear_avatar(pm: Any, profile_id: str, *, updated_at: float | None = None) -> dict[str, Any]:
    """Removes the files and leaves a tombstone (`version: null`, `updated_at`) so bundle merges keep the removal."""
    with pm.lock:
        if not pm.has_profile(profile_id):
            raise ValueError("Profile not found.")
        _remove_avatar_files(pm, profile_id)
        return pm.update_profile_avatar_meta(profile_id, {"version": None, "updated_at": float(updated_at or time.time())})


def _data_url(raw: bytes) -> str:
    return f"data:{AVATAR_MIME};base64,{base64.b64encode(raw).decode('ascii')}"


def can_view_avatar(runtime: Any, profile_id: str) -> bool:
    """A picture is visible when its profile shows it on the lock screen, or that profile is unlocked and active."""
    pm = runtime.passwords
    meta = pm.get_profile_avatar_meta(profile_id) or {}
    if not meta.get("version"):
        return False
    if bool(meta.get("show_on_lock_screen", True)):
        return True
    return bool(pm.unlocked and pm.active_profile_id == profile_id and not getattr(runtime, "guest_session", False))


# ---------------------------------------------------------------------------
# Route handlers
# ---------------------------------------------------------------------------


def _write_gate(runtime: Any) -> str:
    """"" when the active profile may change its picture, else "locked" or "guest"."""
    pw = getattr(runtime, "passwords", None)
    if pw is None or not getattr(pw, "unlocked", False) or not getattr(pw, "active_profile_id", None):
        return "locked"
    if getattr(runtime, "guest_session", False):
        return "guest"
    return ""


def _record(
    runtime: Any, event: str, metrics: dict[str, Any] | None = None, ok: bool = True, duration_ms: float | None = None
) -> None:
    """Counts only: event name plus an enum (source format, rejection reason, toggle). Never ids, names, sizes or pixels."""
    tel = getattr(runtime, "telemetry", None)
    if tel is None:
        return
    try:
        tel.record("profile_avatar", event, ok=ok, metrics=metrics or {}, duration_ms=duration_ms)
    except Exception:
        pass


def _size_param(raw: Any) -> int:
    try:
        size = int(str(raw or "256").strip())
    except ValueError:
        return 256
    return 64 if size <= 64 else 256


def _avatar_view(runtime: Any, pid: str, size: int) -> dict[str, Any]:
    pm = runtime.passwords
    meta = pm.get_profile_avatar_meta(pid) or {}
    view: dict[str, Any] = {
        "profile_id": pid,
        "has_avatar": False,
        "avatar_version": None,
        "show_on_lock_screen": bool(meta.get("show_on_lock_screen", True)),
        "size": size,
        "mime": AVATAR_MIME,
        "data_url": None,
    }
    if can_view_avatar(runtime, pid):
        raw = read_avatar_bytes(pm, pid, size)
        if raw:
            view.update({"has_avatar": True, "avatar_version": meta.get("version"), "data_url": _data_url(raw)})
    return view


def get_avatar(runtime: Any, query: dict[str, str]) -> tuple[dict[str, Any], int]:
    pm = runtime.passwords
    pm.list_profiles()  # runs the autolock check before deciding what is visible
    pid = str(query.get("profile_id") or "").strip()
    if not pid:
        if not (pm.unlocked and pm.active_profile_id):
            return {"ok": False, "error": "profile_id is required while locked."}, 400
        pid = str(pm.active_profile_id)
    if not _is_safe_profile_id(pid) or not pm.has_profile(pid):
        return {"ok": False, "error": "Profile not found."}, 404
    return {"ok": True, **_avatar_view(runtime, pid, _size_param(query.get("size")))}, 200


def list_avatars(runtime: Any, query: dict[str, str]) -> tuple[dict[str, Any], int]:
    """Every visible picture in one call (lock screen and switcher). Hidden and missing ones are omitted."""
    pm = runtime.passwords
    listing = pm.list_profiles()
    size = _size_param(query.get("size") or "64")
    out: dict[str, Any] = {}
    for prof in listing.get("profiles") or []:
        pid = str(prof.get("id") or "")
        if not _is_safe_profile_id(pid):
            continue
        view = _avatar_view(runtime, pid, size)
        if view["has_avatar"]:
            out[pid] = {"avatar_version": view["avatar_version"], "data_url": view["data_url"]}
    return {"ok": True, "size": size, "avatars": out}, 200


def set_avatar(runtime: Any, data: dict[str, Any]) -> tuple[dict[str, Any], int]:
    pm = runtime.passwords
    pm.touch_activity()
    gate = _write_gate(runtime)
    if gate:
        return {"ok": False, "reason": gate, "error": f"unavailable ({gate})"}, 403
    pid = str(pm.active_profile_id)
    t0 = time.perf_counter()
    try:
        raw = decode_avatar_payload(data)
        processed = process_avatar_image(raw, data.get("crop"))
    except AvatarError as exc:
        _record(runtime, "avatar_rejected", {"reason": exc.reason}, ok=False)
        return {"ok": False, "reason": exc.reason, "error": str(exc)}, (413 if exc.reason == "too_large" else 400)
    show = data.get("show_on_lock_screen")
    meta = store_avatar(pm, pid, processed, show_on_lock_screen=(None if show is None else bool(show)))
    _record(runtime, "avatar_set", {"source_format": processed["source_format"]}, duration_ms=(time.perf_counter() - t0) * 1000.0)
    return {
        "ok": True,
        **_avatar_view(runtime, pid, 256),
        "avatar_updated_at": meta.get("updated_at"),
        "profiles": pm.list_profiles(),
    }, 200


def remove_avatar(runtime: Any, data: dict[str, Any]) -> tuple[dict[str, Any], int]:
    pm = runtime.passwords
    pm.touch_activity()
    gate = _write_gate(runtime)
    if gate:
        return {"ok": False, "reason": gate, "error": f"unavailable ({gate})"}, 403
    pid = str(pm.active_profile_id)
    clear_avatar(pm, pid)
    _record(runtime, "avatar_removed")
    return {"ok": True, **_avatar_view(runtime, pid, 256), "profiles": pm.list_profiles()}, 200


def update_avatar_settings(runtime: Any, data: dict[str, Any]) -> tuple[dict[str, Any], int]:
    pm = runtime.passwords
    pm.touch_activity()
    gate = _write_gate(runtime)
    if gate:
        return {"ok": False, "reason": gate, "error": f"unavailable ({gate})"}, 403
    if "show_on_lock_screen" not in data or not isinstance(data.get("show_on_lock_screen"), bool):
        return {"ok": False, "error": "show_on_lock_screen (boolean) is required."}, 400
    pid = str(pm.active_profile_id)
    show = bool(data["show_on_lock_screen"])
    pm.update_profile_avatar_meta(pid, {"show_on_lock_screen": show, "settings_updated_at": time.time()})
    _record(runtime, "avatar_lock_screen_toggled", {"show": show})
    return {"ok": True, **_avatar_view(runtime, pid, 256), "profiles": pm.list_profiles()}, 200


def handle_get(runtime: Any, route: str, query: dict[str, str]) -> tuple[dict[str, Any], int]:
    if route == "/profile/avatar":
        return get_avatar(runtime, query)
    if route == "/profile/avatars":
        return list_avatars(runtime, query)
    return {"ok": False, "error": "not found"}, 404


def handle_post(runtime: Any, route: str, data: dict[str, Any]) -> tuple[dict[str, Any], int]:
    if route == "/profile/avatar":
        return set_avatar(runtime, data)
    if route == "/profile/avatar/delete":
        return remove_avatar(runtime, data)
    if route == "/profile/avatar/settings":
        return update_avatar_settings(runtime, data)
    return {"ok": False, "error": "not found"}, 404


# ---------------------------------------------------------------------------
# `.satzprofile` bundle support (called from satz_profile_bundle)
# ---------------------------------------------------------------------------


def export_avatar_for_bundle(pm: Any, profile_id: str) -> dict[str, Any] | None:
    """
    `{"image_b64": str|None, "updated_at": float, "show_on_lock_screen": bool, "settings_updated_at": float}`,
    or None when the profile never had a picture or a setting. `image_b64: null` with an `updated_at` is a removal.
    """
    meta = pm.get_profile_avatar_meta(profile_id)
    if not meta:
        return None
    out: dict[str, Any] = {
        "updated_at": float(meta.get("updated_at") or 0.0),
        "show_on_lock_screen": bool(meta.get("show_on_lock_screen", True)),
        "settings_updated_at": float(meta.get("settings_updated_at") or 0.0),
        "image_b64": None,
    }
    if meta.get("version"):
        raw = read_avatar_bytes(pm, profile_id, 256)
        if raw:
            out["image_b64"] = base64.b64encode(raw).decode("ascii")
    return out


def _bundle_ts(raw: Any, now: float) -> float:
    try:
        val = float(raw or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if val != val or val < 0.0:
        return 0.0
    return min(val, now)


def merge_avatar_from_bundle(pm: Any, profile_id: str, incoming: Any) -> str:
    """
    Applies a bundle's avatar entry. The picture and the "show on lock screen" setting merge separately,
    each by its own timestamp; the newer side wins (a newer removal beats an older photo). Incoming bytes
    are untrusted and go through the full `process_avatar_image` pipeline again.
    Returns the picture outcome: "set", "removed", "kept_local" or "none".
    """
    if not isinstance(incoming, dict):
        return "none"
    now = time.time()
    in_ts = _bundle_ts(incoming.get("updated_at"), now)
    in_sts = _bundle_ts(incoming.get("settings_updated_at"), now)
    local = pm.get_profile_avatar_meta(profile_id) or {}
    local_ts = float(local.get("updated_at") or 0.0)
    local_sts = float(local.get("settings_updated_at") or 0.0)

    show = incoming.get("show_on_lock_screen")
    if isinstance(show, bool) and (in_sts > local_sts or not local):
        pm.update_profile_avatar_meta(profile_id, {"show_on_lock_screen": show, "settings_updated_at": in_sts})

    if in_ts <= 0.0 or in_ts <= local_ts:
        return "kept_local" if local.get("version") else "none"
    b64 = incoming.get("image_b64")
    if not b64:
        if local.get("version"):
            clear_avatar(pm, profile_id, updated_at=in_ts)
            return "removed"
        return "none"
    try:
        s = str(b64)
        if len(s) > (MAX_BUNDLE_AVATAR_BYTES + 2) // 3 * 4 + 16:
            return "none"
        processed = process_avatar_image(base64.b64decode(s, validate=True))
    except (AvatarError, binascii.Error, ValueError):
        return "none"
    store_avatar(pm, profile_id, processed, updated_at=in_ts)
    return "set"
