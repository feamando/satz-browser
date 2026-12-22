"""
Sharded & precision-normalized checkpoint loader for shipped Planck models.

GitHub rejects individual files >= 100 MB without Git LFS, so shipped Planck
weights live as < 70 MB binary slices alongside a `manifest.json` file. This
module loads both standard single `.pt` checkpoints and sharded `manifest.json`
/ `.pt.partNNN` checkpoints transparently into CPU memory, upcasting any fp16
tensors cleanly to fp32.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import pickle
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

MIN_TORCH_VERSION: tuple[int, int] = (2, 6)

SHIPPED_PLANCK_ALLOWED_SHA256: dict[str, str] = {
    "planck13": "7fb5b98fc59e733cf899dcb5a39fe2df11b22434d4c3bd0446659b89394cf56d",
    "xreader_planck": "c58f6173e5c67e328bda324b402805e64839cc418b17c269616f3602024c4fa7",
}
SHIPPED_PLANCK_SHA256_SET: frozenset[str] = frozenset(SHIPPED_PLANCK_ALLOWED_SHA256.values())


class UntrustedCheckpointError(RuntimeError):
    """Raised when a checkpoint requires legacy pickle loading without per-hash user trust."""

    def __init__(self, path: str, sha256: str, reason: str = "") -> None:
        self.path = str(path)
        self.sha256 = str(sha256).lower()
        self.reason = str(reason or "Checkpoint requires legacy serialization.")
        super().__init__(
            f"Checkpoint '{self.path}' (sha256={self.sha256[:16]}...) requires explicit one-time trust confirmation: {self.reason}"
        )


def ensure_safe_torch_version(torch_mod: Any = None) -> tuple[int, int]:
    if torch_mod is None:
        import torch as torch_mod
    raw = str(getattr(torch_mod, "__version__", "") or "").strip()
    m = re.match(r"^\s*(\d+)\.(\d+)", raw)
    if not m:
        raise RuntimeError(f"Unrecognized PyTorch version: {raw!r}")
    ver = (int(m.group(1)), int(m.group(2)))
    if ver < MIN_TORCH_VERSION:
        raise RuntimeError(
            f"PyTorch >= {MIN_TORCH_VERSION[0]}.{MIN_TORCH_VERSION[1]} is required for safe model loading (found {raw})."
        )
    return ver


def _is_shipped_planck_manifest(manifest_path: Path) -> bool:
    try:
        resolved = manifest_path.resolve()
        shipped_root = (Path(__file__).resolve().parent.parent.parent.parent / "models" / "planck").resolve()
        return shipped_root in resolved.parents
    except Exception:
        return False


def verify_planck_manifest_integrity(
    manifest_path: Path,
    *,
    require_allowlist: bool | None = None,
) -> tuple[bytes, str]:
    p = manifest_path.resolve()
    parent_resolved = p.parent.resolve()
    meta = json.loads(p.read_text(encoding="utf-8"))
    parts = meta.get("parts") or []
    if not parts:
        raise FileNotFoundError(f"Empty parts list in checkpoint manifest: {p}")

    buf = io.BytesIO()
    for name in parts:
        part_path = (parent_resolved / str(name)).resolve()
        if part_path.parent != parent_resolved:
            raise ValueError(f"Unsafe shard path in manifest: {name}")
        if not part_path.is_file():
            raise FileNotFoundError(f"Missing checkpoint shard: {part_path}")
        buf.write(part_path.read_bytes())

    raw_bytes = buf.getvalue()
    declared_total = int(meta.get("total_bytes") or 0)
    if declared_total > 0 and len(raw_bytes) != declared_total:
        raise RuntimeError(
            f"Shard byte count mismatch for {p}: expected {declared_total}, got {len(raw_bytes)}"
        )

    actual_sha = hashlib.sha256(raw_bytes).hexdigest().lower()
    declared_sha = str(meta.get("sha256") or "").strip().lower()
    enforce_allow = _is_shipped_planck_manifest(p) if require_allowlist is None else bool(require_allowlist)

    if declared_sha:
        if not hmac.compare_digest(actual_sha, declared_sha):
            raise RuntimeError(
                f"Planck shard SHA-256 mismatch for {p}: expected {declared_sha}, got {actual_sha}"
            )
    elif enforce_allow:
        raise RuntimeError(f"Missing sha256 in shipped Planck manifest: {p}")

    if enforce_allow:
        expected_slot_sha = SHIPPED_PLANCK_ALLOWED_SHA256.get(parent_resolved.name)
        if expected_slot_sha:
            if not hmac.compare_digest(actual_sha, expected_slot_sha):
                raise RuntimeError(
                    f"Shipped Planck shard digest rejected for {parent_resolved.name}: {actual_sha}"
                )
        elif actual_sha not in SHIPPED_PLANCK_SHA256_SET:
            raise RuntimeError(f"Shipped Planck shard digest not in allowlist: {actual_sha}")

    return raw_bytes, actual_sha


def _looks_like_weights_only_rejection(exc: BaseException) -> bool:
    if isinstance(exc, pickle.UnpicklingError):
        return True
    msg = f"{type(exc).__name__}: {exc}".lower()
    return (
        "weights only" in msg
        or "weights_only" in msg
        or "weightsunpickler" in msg
        or "unsupported global" in msg
        or "global" in msg and "was not an allowed" in msg
    )


def safe_torch_load(
    src: str | Path | io.BytesIO | bytes,
    *,
    map_location: Any = "cpu",
    label: str = "",
    trusted_hashes: Iterable[str] | None = None,
    is_hash_trusted: Callable[[str], bool] | None = None,
    verify_only: bool = False,
) -> Any:
    import torch

    ensure_safe_torch_version(torch)
    src_label = label or (str(src) if isinstance(src, (str, Path)) else "<memory-checkpoint>")
    if isinstance(src, bytes):
        raw = src
    elif isinstance(src, io.BytesIO):
        raw = src.getvalue()
    else:
        raw = Path(src).read_bytes()

    digest = hashlib.sha256(raw).hexdigest().lower()
    try:
        loaded = torch.load(io.BytesIO(raw), map_location=map_location, weights_only=True)
        if verify_only:
            return {"sha256": digest, "weights_only": True}
        return loaded
    except Exception as exc:
        if not _looks_like_weights_only_rejection(exc):
            raise
        normalized_set = {str(h or "").strip().lower() for h in (trusted_hashes or []) if h}
        trusted = (digest in normalized_set) or (callable(is_hash_trusted) and bool(is_hash_trusted(digest)))
        if not trusted:
            raise UntrustedCheckpointError(src_label, digest, str(exc)) from exc
        loaded = torch.load(io.BytesIO(raw), map_location=map_location, weights_only=False)
        if verify_only:
            return {"sha256": digest, "weights_only": False, "trusted": True}
        return loaded


def _upcast_fp16_state_dict(sd: dict[str, Any]) -> dict[str, Any]:
    import torch

    out: dict[str, Any] = {}
    for k, v in sd.items():
        if hasattr(v, "dtype") and v.dtype == torch.float16:
            out[k] = v.float()
        else:
            out[k] = v
    return out


def load_sharded_or_pt(
    path: str | Path,
    *,
    trusted_hashes: Iterable[str] | None = None,
    is_hash_trusted: Callable[[str], bool] | None = None,
    require_shipped_allowlist: bool | None = None,
    verify_only: bool = False,
) -> dict[str, Any]:
    p = Path(path)
    if p.is_dir():
        manifest = p / "manifest.json"
        if manifest.is_file():
            p = manifest
        else:
            for cand_name in ("reader.pt", "best.pt", "final.pt", "model.pt"):
                if (p / cand_name).is_file():
                    p = p / cand_name
                    break

    if p.name == "manifest.json" or p.suffix.lower() == ".json":
        raw_bytes, _ = verify_planck_manifest_integrity(p, require_allowlist=require_shipped_allowlist)
        ck = safe_torch_load(
            raw_bytes,
            map_location="cpu",
            label=str(p),
            trusted_hashes=trusted_hashes,
            is_hash_trusted=is_hash_trusted,
            verify_only=verify_only,
        )
    elif p.is_file():
        ck = safe_torch_load(
            p,
            map_location="cpu",
            label=str(p),
            trusted_hashes=trusted_hashes,
            is_hash_trusted=is_hash_trusted,
            verify_only=verify_only,
        )
    else:
        part0 = Path(f"{p}.part000")
        if part0.is_file():
            buf = io.BytesIO()
            idx = 0
            while True:
                part_p = Path(f"{p}.part{idx:03d}")
                if not part_p.is_file():
                    break
                buf.write(part_p.read_bytes())
                idx += 1
            ck = safe_torch_load(
                buf.getvalue(),
                map_location="cpu",
                label=str(p),
                trusted_hashes=trusted_hashes,
                is_hash_trusted=is_hash_trusted,
                verify_only=verify_only,
            )
        else:
            raise FileNotFoundError(f"Checkpoint not found: {path}")

    if verify_only:
        return ck
    if isinstance(ck, dict):
        for container_key in ("lm", "model"):
            if isinstance(ck.get(container_key), dict):
                ck[container_key] = _upcast_fp16_state_dict(ck[container_key])
        if "lm" not in ck and "model" not in ck and "tok_mu.weight" in ck:
            ck = _upcast_fp16_state_dict(ck)
    return ck


def resolve_tokenizer_path(
    raw_tokenizer: str | Path | None,
    checkpoint_path: str | Path | None = None,
) -> Path:
    vendor_root = Path(__file__).resolve().parent.parent.parent
    sidecar_root = vendor_root.parent
    candidates: list[Path] = []
    if raw_tokenizer:
        rt = Path(raw_tokenizer)
        candidates.append(rt)
        if checkpoint_path:
            cp = Path(checkpoint_path)
            candidates.append(cp.parent / rt.name)
            candidates.append(cp.parent.parent / rt.name)
        candidates.append(vendor_root / rt)
        candidates.append(sidecar_root / "models" / "planck" / rt.name)
        candidates.append(Path.cwd() / rt)
    candidates.extend(
        [
            sidecar_root / "models" / "planck" / "tokenizer.model",
            vendor_root / "data" / "wikipedia" / "tokenizer.model",
        ]
    )
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return Path(raw_tokenizer or "tokenizer.model")
