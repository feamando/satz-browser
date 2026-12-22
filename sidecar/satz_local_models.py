"""
Local model packaging, Hugging Face downloader, custom path manager,
and shipped Planck runtime discovery for Satz.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from planck_vendor.src.planck3.ckpt_io import (
    MIN_TORCH_VERSION,
    SHIPPED_PLANCK_ALLOWED_SHA256,
    SHIPPED_PLANCK_SHA256_SET,
    UntrustedCheckpointError,
    ensure_safe_torch_version,
    load_sharded_or_pt,
    safe_torch_load,
    verify_planck_manifest_integrity,
)

ensure_safe_torch_version  # Re-exported runtime floor helper

SIDE_ROOT = Path(__file__).resolve().parent
VENDOR_PLANCK_ROOT = SIDE_ROOT / "planck_vendor"
SHIPPED_PLANCK_DIR = SIDE_ROOT / "models" / "planck"
SHIPPED_PLANCK_READER = SHIPPED_PLANCK_DIR / "xreader_planck" / "manifest.json"
SHIPPED_PLANCK_ENCODER = SHIPPED_PLANCK_DIR / "planck13" / "manifest.json"
SHIPPED_PLANCK_TOKENIZER = SHIPPED_PLANCK_DIR / "tokenizer.model"

HF_CURATED_CATALOG: list[dict[str, Any]] = [
    {
        "repo_id": "Qwen/Qwen2.5-1.5B-Instruct",
        "label": "Qwen 2.5 1.5B Instruct",
        "approx_size": "~3.1 GB",
        "gated": False,
        "notes": "Fast, ungated local chat & tool-use starter model for Mac Apple Silicon / CPU.",
    },
    {
        "repo_id": "Qwen/Qwen2.5-3B-Instruct",
        "label": "Qwen 2.5 3B Instruct",
        "approx_size": "~6.2 GB",
        "gated": False,
        "notes": "Balanced quality/speed local model with strong structured instruction following.",
    },
    {
        "repo_id": "Qwen/Qwen3-4B",
        "label": "Qwen 3 4B",
        "approx_size": "~8.0 GB",
        "gated": False,
        "notes": "Strong local reasoning & multilingual chat without gated license.",
    },
    {
        "repo_id": "HuggingFaceTB/SmolLM2-1.7B-Instruct",
        "label": "SmolLM2 1.7B Instruct",
        "approx_size": "~3.4 GB",
        "gated": False,
        "notes": "Compact Apache-2.0 chat model for low-RAM laptops.",
    },
    {
        "repo_id": "google/gemma-3-4b-it",
        "label": "Gemma 3 4B IT",
        "approx_size": "~8.0 GB",
        "gated": True,
        "notes": "Google Gemma 3 (requires accepting license on huggingface.co + HF token).",
    },
    {
        "repo_id": "google/gemma-4-E4B-it",
        "label": "Gemma 4 E4B IT",
        "approx_size": "~15.3 GB",
        "gated": True,
        "notes": "Reference local multimodal Satz model (requires HF token + 16 GB+ GPU/unified RAM).",
    },
]

HF_WHISPER_CATALOG: list[dict[str, Any]] = [
    {
        "id": "whisper:Systran/faster-whisper-tiny.en",
        "repo_id": "Systran/faster-whisper-tiny.en",
        "label": "Whisper Tiny (English)",
        "approx_size": "~75 MB",
        "approx_bytes": 75_000_000,
        "gated": False,
        "recommended": False,
        "multilingual": False,
        "backend": "faster-whisper",
        "notes": "Fastest CPU dictation model for quick voice prompts on any laptop.",
    },
    {
        "id": "whisper:Systran/faster-whisper-small",
        "repo_id": "Systran/faster-whisper-small",
        "label": "Whisper Small",
        "approx_size": "~485 MB",
        "approx_bytes": 485_000_000,
        "gated": False,
        "recommended": True,
        "multilingual": True,
        "backend": "faster-whisper",
        "notes": "Recommended default for fast multilingual CPU transcription.",
    },
    {
        "id": "whisper:Systran/faster-whisper-medium",
        "repo_id": "Systran/faster-whisper-medium",
        "label": "Whisper Medium",
        "approx_size": "~1.5 GB",
        "approx_bytes": 1_500_000_000,
        "gated": False,
        "recommended": False,
        "multilingual": True,
        "backend": "faster-whisper",
        "notes": "Higher accuracy multilingual transcription for meetings with technical terms.",
    },
    {
        "id": "whisper:Systran/faster-whisper-large-v3-turbo",
        "repo_id": "Systran/faster-whisper-large-v3-turbo",
        "label": "Whisper Large v3 Turbo",
        "approx_size": "~1.6 GB",
        "approx_bytes": 1_600_000_000,
        "gated": False,
        "recommended": False,
        "multilingual": True,
        "backend": "faster-whisper",
        "notes": "Highest local accuracy (best on Apple Silicon or CUDA GPU).",
    },
]
_HF_WHISPER_REPO_IDS = {str(item["repo_id"]).lower() for item in HF_WHISPER_CATALOG}

_HF_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
_HF_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SKIP_EXTS = (".msgpack", ".h5", ".ot", ".onnx", ".tflite", ".pb")
_SKIP_PREFIXES = ("original/", "flax_model", "tf_model", "rust_model", ".git/")
_WEIGHT_EXTS = (".safetensors", ".bin", ".pt", ".pth", ".npz")
_HF_ALLOWED_HOST = "huggingface.co"


def build_safe_from_pretrained_kwargs(model_ref: str | Path, **extra: Any) -> dict[str, Any]:
    """Builds strict Transformers `from_pretrained` kwargs forcing `trust_remote_code=False` and `use_safetensors=True` when available."""
    kwargs: dict[str, Any] = dict(extra)
    kwargs["trust_remote_code"] = False
    p = Path(str(model_ref))
    if p.is_dir():
        has_safetensors = any(f.is_file() for f in p.glob("*.safetensors")) or any(
            f.is_file() for f in p.rglob("*.safetensors")
        )
        has_pickle_weights = any(
            f.is_file() and f.name.lower().endswith((".bin", ".pt", ".pth"))
            for f in p.iterdir()
        )
        if has_safetensors or not has_pickle_weights:
            kwargs["use_safetensors"] = True
    else:
        kwargs.setdefault("use_safetensors", True)
    return kwargs


def _file_sha256_hex(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _git_blob_sha1_hex(path: Path) -> str:
    raw = path.read_bytes()
    hdr = f"blob {len(raw)}\0".encode("utf-8")
    return hashlib.sha1(hdr + raw).hexdigest().lower()


def _is_whisper_repo_id(repo_id: str) -> bool:
    rid = (repo_id or "").strip().lower()
    if not rid:
        return False
    return rid in _HF_WHISPER_REPO_IDS or "faster-whisper" in rid or "/whisper-" in rid


def _mask_secret(tok: str) -> str:
    t = (tok or "").strip()
    if not t:
        return ""
    if len(t) >= 10:
        return f"{t[:5]}...{t[-4:]}"
    return "***"


def _dir_size_bytes(path: Path) -> int:
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    if not path.is_dir():
        return 0
    total = 0
    try:
        for child in path.rglob("*"):
            if child.is_file():
                try:
                    total += child.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _is_hf_llm_dir_valid(path: Path) -> tuple[bool, str]:
    if path.is_file():
        path = path.parent
    if not path.is_dir():
        return False, f"Directory does not exist: {path}"
    if not (path / "config.json").is_file():
        return False, f"Missing config.json in model folder: {path}"
    has_weights = any(
        (
            f.is_file()
            and (
                f.name.endswith(_WEIGHT_EXTS)
                or f.name in ("model.safetensors.index.json", "pytorch_model.bin.index.json")
            )
        )
        for f in path.iterdir()
    )
    if not has_weights:
        return False, f"No model weight files (.safetensors / .bin / .pt) found in {path}"
    return True, ""


def _is_whisper_dir_valid(path: Path) -> tuple[bool, str]:
    if path.is_file():
        path = path.parent
    if not path.is_dir():
        return False, f"Directory does not exist: {path}"
    ct2_bin = (path / "model.bin").is_file()
    has_vocab = any((path / fn).is_file() for fn in ("vocabulary.txt", "vocabulary.json", "tokenizer.json", "config.json"))
    if ct2_bin and has_vocab:
        return True, ""
    ok_hf, _ = _is_hf_llm_dir_valid(path)
    if ok_hf:
        return True, ""
    return False, f"No valid Whisper CTranslate2 (model.bin) or Transformers weights found in {path}"


def _resolve_checkpoint_target(raw_path: str | Path) -> Path | None:
    p = Path(str(raw_path or "").strip()).expanduser()
    if not str(p):
        return None
    if p.is_file():
        return p
    if p.is_dir():
        for cand_name in ("manifest.json", "reader.pt", "best.pt", "final.pt", "model.pt"):
            cand = p / cand_name
            if cand.is_file():
                return cand
        for pt in sorted(p.glob("*.pt")):
            if pt.is_file():
                return pt
        return None
    if Path(f"{p}.part000").is_file():
        return p
    return None


def _pick_hf_repo_files(siblings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    names = [str(s.get("rfilename") or s.get("path") or "") for s in siblings]
    has_safetensors = any(n.endswith(".safetensors") and "/" not in n for n in names) or any(
        n.endswith(".safetensors") and not n.startswith(_SKIP_PREFIXES) for n in names
    )
    chosen: list[dict[str, Any]] = []
    for s in siblings:
        fn = str(s.get("rfilename") or s.get("path") or "").strip()
        if not fn or fn.startswith("."):
            if fn != ".gitattributes":
                continue
            continue
        low = fn.lower()
        if low.startswith(_SKIP_PREFIXES) or low.endswith(_SKIP_EXTS):
            continue
        if has_safetensors and low.endswith((".bin", ".pt", ".pth")):
            continue
        if low in ("readme.md", "license", "license.txt", "notice"):
            continue
        sz = s.get("size")
        lfs_obj = s.get("lfs") if isinstance(s.get("lfs"), dict) else {}
        if sz is None and lfs_obj:
            sz = lfs_obj.get("size")
        sha256_hex = str(lfs_obj.get("sha256") or "").strip().lower()
        git_oid = str(s.get("oid") or "").strip().lower()
        entry: dict[str, Any] = {"path": fn, "size": int(sz or 0)}
        if _SHA256_HEX_RE.match(sha256_hex):
            entry["sha256"] = sha256_hex
        if _HF_COMMIT_SHA_RE.match(git_oid):
            entry["oid"] = git_oid
        chosen.append(entry)
    return chosen


def open_native_file_dialog(mode: str = "directory", title: str = "Select model") -> tuple[str, bool, str]:
    """Opens a native OS folder/file chooser cleanly on Windows, macOS, and Linux."""
    norm_mode = (mode or "directory").strip().lower()
    safe_title = re.sub(r'["`$\\]', "", title or "Select model")[:80]

    if sys.platform == "darwin":
        if norm_mode == "directory":
            script = f'POSIX path of (choose folder with prompt "{safe_title}")'
        else:
            script = f'POSIX path of (choose file with prompt "{safe_title}")'
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0:
            err = (proc.stderr or "").strip()
            if "-128" in err or "User canceled" in err or "cancelled" in err.lower():
                return "", True, ""
            return "", False, err or "macOS file picker failed"
        return (proc.stdout or "").strip(), False, ""

    if sys.platform == "win32":
        if norm_mode == "directory":
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                "$d.Description = [string]$env:SATZ_PICKER_TITLE; "
                "$d.ShowNewFolderButton = $true; "
                "$res = $d.ShowDialog(); "
                "if ($res -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"
            )
        else:
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$d = New-Object System.Windows.Forms.OpenFileDialog; "
                "$d.Title = [string]$env:SATZ_PICKER_TITLE; "
                "$d.Filter = 'Model files (*.pt;manifest.json;*.safetensors;config.json)|*.pt;*.json;*.safetensors|All files (*.*)|*.*'; "
                "$res = $d.ShowDialog(); "
                "if ($res -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.FileName }"
            )
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        ps_env = {**os.environ, "SATZ_PICKER_TITLE": safe_title}
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=180,
            creationflags=flags,
            env=ps_env,
        )
        if proc.returncode != 0:
            return "", False, (proc.stderr or "").strip() or "Windows file picker failed"
        selected = (proc.stdout or "").strip()
        if not selected:
            return "", True, ""
        return selected, False, ""

    # Linux fallback
    for tool in ("zenity", "kdialog"):
        if shutil.which(tool):
            if tool == "zenity":
                args = ["zenity", "--file-selection", f"--title={safe_title}"]
                if norm_mode == "directory":
                    args.append("--directory")
            else:
                args = ["kdialog", "--title", safe_title]
                args.append("--getexistingdirectory" if norm_mode == "directory" else "--getopenfilename")
            proc = subprocess.run(args, capture_output=True, text=True, timeout=180)
            if proc.returncode != 0:
                return "", True, ""
            return (proc.stdout or "").strip(), False, ""
    return "", False, "No native file picker utility found on this system; paste the path directly."


class LocalModelManager:
    """Manages local model paths, shipped Planck discovery, and HF downloads."""

    def __init__(self, runtime: Any):
        self.runtime = runtime
        self.lock = threading.RLock()
        self.app_data_dir = runtime.legacy_store_path.parent
        self.models_dir = self.app_data_dir / "models"
        self.whisper_dir = self.models_dir / "whisper"
        self.config_path = self.app_data_dir / "local_models.json"
        self._session_hf_token: str = ""
        self._downloads: dict[str, dict[str, Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._data: dict[str, Any] = self._load_config()

    def _default_data(self) -> dict[str, Any]:
        return {
            "version": 1,
            "custom_llms": [],
            "whisper_models": [],
            "trusted_checkpoint_sha256s": {},
            "overrides": {
                "chat_llm_path": "",
                "whisper_path": "",
                "hertz_reader_path": "",
                "planck_reader_path": "",
                "planck13_encoder_path": "",
                "planck_tokenizer_path": "",
            },
        }

    def _load_config(self) -> dict[str, Any]:
        base = self._default_data()
        if self.config_path.is_file():
            try:
                parsed = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    if isinstance(parsed.get("custom_llms"), list):
                        base["custom_llms"] = [
                            dict(x) for x in parsed["custom_llms"] if isinstance(x, dict) and x.get("path")
                        ]
                    if isinstance(parsed.get("whisper_models"), list):
                        base["whisper_models"] = [
                            dict(x) for x in parsed["whisper_models"] if isinstance(x, dict) and x.get("path")
                        ]
                    if isinstance(parsed.get("trusted_checkpoint_sha256s"), dict):
                        base["trusted_checkpoint_sha256s"] = {
                            str(k).strip().lower(): dict(v) if isinstance(v, dict) else {"trusted_at": time.time()}
                            for k, v in parsed["trusted_checkpoint_sha256s"].items()
                            if _SHA256_HEX_RE.match(str(k or "").strip())
                        }
                    if isinstance(parsed.get("overrides"), dict):
                        for k in base["overrides"]:
                            val = str(parsed["overrides"].get(k) or "").strip()
                            if val:
                                base["overrides"][k] = val
            except Exception:
                pass
        return base

    def is_checkpoint_hash_trusted(self, sha256_hex: str) -> bool:
        norm = str(sha256_hex or "").strip().lower()
        if not _SHA256_HEX_RE.match(norm):
            return False
        if norm in SHIPPED_PLANCK_SHA256_SET:
            return True
        with self.lock:
            return norm in (self._data.get("trusted_checkpoint_sha256s") or {})

    def trust_checkpoint_hash(self, sha256_hex: str, path: str = "") -> dict[str, Any]:
        norm = str(sha256_hex or "").strip().lower()
        if not _SHA256_HEX_RE.match(norm):
            return {"ok": False, "error": "Invalid SHA-256 checkpoint digest."}
        with self.lock:
            trusted = self._data.setdefault("trusted_checkpoint_sha256s", {})
            trusted[norm] = {
                "path": str(path or ""),
                "trusted_at": time.time(),
            }
            self._save_config()
        return {"ok": True, "sha256": norm, "path": str(path or "")}

    def _save_config(self) -> None:
        from satz_passwords import atomic_write_text

        self.app_data_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            self.config_path,
            json.dumps(self._data, indent=2, ensure_ascii=False) + "\n",
            private=False,
        )

    def resolve_hf_token(self, explicit_token: str = "") -> str:
        if (explicit_token or "").strip():
            return explicit_token.strip()
        if self._session_hf_token:
            return self._session_hf_token
        if getattr(self.runtime, "passwords", None) is not None and self.runtime.passwords.unlocked:
            env_map = self.runtime.passwords.get_unlocked_credentials_map()
            for env_name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
                val = str(env_map.get(env_name) or "").strip()
                if val:
                    return val
        if hasattr(self.runtime, "store") and self.runtime.store is not None:
            try:
                with self.runtime.store_lock:
                    row = self.runtime.store.db.execute(
                        "SELECT value FROM satz_meta WHERE key = 'hf_access_token'"
                    ).fetchone()
                    if row and row["value"]:
                        return str(row["value"]).strip()
            except Exception:
                pass
        for env_name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
            val = str(os.environ.get(env_name) or "").strip()
            if val:
                return val
        return ""

    def save_hf_token(self, token: str = "", clear: bool = False) -> dict[str, Any]:
        clean = (token or "").strip()
        with self.lock:
            if clear:
                self._session_hf_token = ""
                if getattr(self.runtime, "passwords", None) is not None and self.runtime.passwords.unlocked:
                    cur = self.runtime.passwords.get_unlocked_credentials_map()
                    for k in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
                        cur.pop(k, None)
                    self.runtime.passwords._unlocked_env_cache = cur
                    self.runtime.passwords._persist_active_vault(cur)
                with self.runtime.store_lock:
                    self.runtime.store.db.execute(
                        "DELETE FROM satz_meta WHERE key = 'hf_access_token'"
                    )
                    self.runtime.store.db.commit()
                return {"ok": True, "hf_token_configured": False, "hf_token_masked": ""}

            if not clean:
                return {"ok": False, "error": "Enter a Hugging Face token first."}
            self._session_hf_token = clean
            if getattr(self.runtime, "passwords", None) is not None and self.runtime.passwords.unlocked:
                self.runtime.passwords.save_raw_env(f"HF_TOKEN={clean}")
            with self.runtime.store_lock:
                self.runtime.store.db.execute(
                    "INSERT OR REPLACE INTO satz_meta (key, value) VALUES (?, ?)",
                    ("hf_access_token", clean),
                )
                self.runtime.store.db.commit()
            return {
                "ok": True,
                "hf_token_configured": True,
                "hf_token_masked": _mask_secret(clean),
            }

    def list_custom_llms(self) -> list[dict[str, Any]]:
        with self.lock:
            out: list[dict[str, Any]] = []
            for entry in self._data.get("custom_llms") or []:
                p = Path(str(entry.get("path") or ""))
                ok, err = _is_hf_llm_dir_valid(p)
                out.append(
                    {
                        "id": str(entry.get("id") or ""),
                        "label": str(entry.get("label") or p.name),
                        "repo_id": str(entry.get("repo_id") or ""),
                        "path": str(p),
                        "source": str(entry.get("source") or "local_path"),
                        "ready": ok,
                        "error": err,
                        "size_bytes": int(entry.get("size_bytes") or (_dir_size_bytes(p) if p.exists() else 0)),
                        "added_at": float(entry.get("added_at") or 0.0),
                    }
                )
            return out

    def get_custom_llm_by_id(self, model_id: str) -> dict[str, Any] | None:
        mid = (model_id or "").strip()
        if not mid:
            return None
        for entry in self.list_custom_llms():
            if entry["id"] == mid:
                return entry
        return None

    def resolve_chat_llm_dir(self, model_id: str | None = None) -> Path:
        mid = (model_id or "").strip()
        if mid and mid != "gemma-4-e4b":
            if mid in ("planck3 (web)", "planck (reader)", "hertz (reader)", "template", "heuristic"):
                return self.models_dir / "__non_llm__"
            custom = self.get_custom_llm_by_id(mid)
            if custom and custom["path"]:
                return Path(custom["path"])
            cand_p = Path(mid).expanduser()
            if (os.sep in mid or "/" in mid or cand_p.is_absolute()) and cand_p.is_dir():
                return cand_p
            return self.models_dir / "__missing_custom_llm__"

        with self.lock:
            ov = str((self._data.get("overrides") or {}).get("chat_llm_path") or "").strip()
            if ov:
                p_ov = Path(ov).expanduser()
                if p_ov.exists():
                    return p_ov

        # Managed HF Gemma 4 E4B directory inside app data
        for slug in ("google--gemma-4-E4B-it", "google--gemma-4-e4b-it", "gemma-4-e4b-it"):
            cand = self.models_dir / slug
            if _is_hf_llm_dir_valid(cand)[0]:
                return cand

        # Registered Gemma 4 E4B custom entry
        for entry in self.list_custom_llms():
            if (
                entry["ready"]
                and (
                    "gemma-4-e4b" in entry["id"].lower()
                    or "gemma-4-e4b" in entry["repo_id"].lower()
                    or "gemma-4-e4b" in Path(entry["path"]).name.lower()
                )
            ):
                return Path(entry["path"])

        raw_rel = str(getattr(self.runtime, "gemma_rel_path", "models/gemma-4-e4b-it") or "models/gemma-4-e4b-it")
        p = Path(raw_rel).expanduser()
        if p.is_absolute():
            return p
        side_cand = SIDE_ROOT / p
        if side_cand.exists():
            return side_cand
        return self.runtime.sgs_root / p

    def has_ready_local_llm(self, model_id: str | None = None) -> bool:
        target = self.resolve_chat_llm_dir(model_id)
        if _is_hf_llm_dir_valid(target)[0]:
            return True
        if not model_id or model_id == "gemma-4-e4b":
            return False
        return False

    def first_ready_local_llm_id(self) -> str | None:
        if _is_hf_llm_dir_valid(self.resolve_chat_llm_dir("gemma-4-e4b"))[0]:
            return "gemma-4-e4b"
        for entry in self.list_custom_llms():
            if entry["ready"]:
                return entry["id"]
        return None

    def resolve_hertz_reader_ckpt(self) -> Path | None:
        with self.lock:
            ov = str((self._data.get("overrides") or {}).get("hertz_reader_path") or "").strip()
            if ov:
                t = _resolve_checkpoint_target(ov)
                if t is not None:
                    return t
        for rel in (
            "checkpoints/xreader_hertz_rc/reader.pt",
            "checkpoints/xreader_hertz/reader.pt",
            "checkpoints/xreader_hertz_r7/reader.pt",
        ):
            cand = self.runtime.sgs_root / rel
            if cand.exists():
                return cand
        return None

    def resolve_planck_reader_ckpt(self) -> tuple[Path | None, str]:
        with self.lock:
            ov = str((self._data.get("overrides") or {}).get("planck_reader_path") or "").strip()
            if ov:
                t = _resolve_checkpoint_target(ov)
                if t is not None:
                    return t, "custom"
        for rel in (
            "checkpoints/xreader_planck_rc/reader.pt",
            "checkpoints/xreader_planck_p15rc/reader.pt",
            "checkpoints/xreader_planck/reader.pt",
            "checkpoints/xreader_planck_r7/reader.pt",
        ):
            cand = self.runtime.sgs_root / rel
            if cand.exists():
                return cand, "local_sgs"
        if SHIPPED_PLANCK_READER.is_file():
            try:
                verify_planck_manifest_integrity(SHIPPED_PLANCK_READER, require_allowlist=True)
                return SHIPPED_PLANCK_READER, "shipped"
            except Exception:
                return None, "missing"
        return None, "missing"

    def resolve_planck13_encoder(self) -> tuple[Path | None, Path | None, str]:
        with self.lock:
            ov_ckpt = str((self._data.get("overrides") or {}).get("planck13_encoder_path") or "").strip()
            ov_tok = str((self._data.get("overrides") or {}).get("planck_tokenizer_path") or "").strip()
        tok_override = Path(ov_tok).expanduser() if ov_tok else None
        if ov_ckpt:
            t = _resolve_checkpoint_target(ov_ckpt)
            if t is not None:
                tok = (
                    tok_override
                    if (tok_override and tok_override.is_file())
                    else (t.parent / "tokenizer.model" if (t.parent / "tokenizer.model").is_file() else None)
                )
                if tok is None:
                    sgs_tok = self.runtime.sgs_root / "data" / "wikipedia" / "tokenizer.model"
                    tok = sgs_tok if sgs_tok.is_file() else (SHIPPED_PLANCK_TOKENIZER if SHIPPED_PLANCK_TOKENIZER.is_file() else None)
                return t, tok, "custom"

        sgs_ckpt = self.runtime.sgs_root / "checkpoints" / "planck13" / "best.pt"
        sgs_tok = self.runtime.sgs_root / "data" / "wikipedia" / "tokenizer.model"
        if sgs_ckpt.is_file() and sgs_tok.is_file():
            return sgs_ckpt, sgs_tok, "local_sgs"

        if SHIPPED_PLANCK_ENCODER.is_file() and SHIPPED_PLANCK_TOKENIZER.is_file():
            try:
                verify_planck_manifest_integrity(SHIPPED_PLANCK_ENCODER, require_allowlist=True)
                return SHIPPED_PLANCK_ENCODER, SHIPPED_PLANCK_TOKENIZER, "shipped"
            except Exception:
                return None, None, "missing"

        return None, None, "missing"

    def list_whisper_models(self) -> list[dict[str, Any]]:
        """Lists catalog + locally installed/linked Whisper models with readiness & download progress."""
        with self.lock:
            saved_list = [dict(x) for x in (self._data.get("whisper_models") or []) if isinstance(x, dict)]
            ov_path = str((self._data.get("overrides") or {}).get("whisper_path") or "").strip()
            downloads = [dict(v) for v in self._downloads.values()]

        dl_by_repo: dict[str, dict[str, Any]] = {}
        for dl in sorted(downloads, key=lambda x: float(x.get("started_at") or 0.0)):
            rid = str(dl.get("repo_id") or "").strip()
            if rid:
                dl_by_repo[rid] = dl

        saved_by_repo: dict[str, dict[str, Any]] = {}
        saved_by_id: dict[str, dict[str, Any]] = {}
        for entry in saved_list:
            mid = str(entry.get("id") or "")
            rid = str(entry.get("repo_id") or "")
            if mid:
                saved_by_id[mid] = entry
            if rid:
                saved_by_repo[rid] = entry

        out: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in HF_WHISPER_CATALOG:
            rid = str(item["repo_id"])
            mid = str(item["id"])
            seen_ids.add(mid)
            slug = rid.replace("/", "--")
            saved = saved_by_id.get(mid) or saved_by_repo.get(rid)
            cand_dir = Path(str(saved.get("path"))) if (saved and saved.get("path")) else (self.whisper_dir / slug)
            ready = _is_whisper_dir_valid(cand_dir)[0]
            dl = dl_by_repo.get(rid)
            out.append(
                {
                    **item,
                    "path": str(cand_dir) if (saved or cand_dir.exists()) else "",
                    "ready": ready,
                    "size_bytes": _dir_size_bytes(cand_dir) if ready else int(item.get("approx_bytes") or 0),
                    "source": str(saved.get("source") or "huggingface") if saved else "huggingface",
                    "download": dl if (dl and dl.get("state") in ("queued", "downloading", "error")) else None,
                }
            )

        for entry in saved_list:
            mid = str(entry.get("id") or "").strip()
            if not mid or mid in seen_ids:
                continue
            seen_ids.add(mid)
            cand_dir = Path(str(entry.get("path") or ""))
            ready = _is_whisper_dir_valid(cand_dir)[0]
            rid = str(entry.get("repo_id") or "")
            dl = dl_by_repo.get(rid) if rid else None
            out.append(
                {
                    "id": mid,
                    "repo_id": rid,
                    "label": str(entry.get("label") or cand_dir.name or mid),
                    "approx_size": "",
                    "approx_bytes": int(entry.get("size_bytes") or 0),
                    "gated": False,
                    "recommended": False,
                    "multilingual": True,
                    "backend": "ctranslate2" if (cand_dir / "model.bin").is_file() else "transformers",
                    "notes": f"Local folder ({cand_dir.name})",
                    "path": str(cand_dir),
                    "ready": ready,
                    "size_bytes": _dir_size_bytes(cand_dir) if ready else 0,
                    "source": str(entry.get("source") or "local_path"),
                    "download": dl if (dl and dl.get("state") in ("queued", "downloading", "error")) else None,
                }
            )

        if self.whisper_dir.is_dir():
            for child in sorted(self.whisper_dir.iterdir()):
                if not child.is_dir() or child.name.endswith(".part"):
                    continue
                if any(str(x.get("path") or "") == str(child) for x in out):
                    continue
                if _is_whisper_dir_valid(child)[0]:
                    mid = f"whisper:local:{child.name}"
                    if mid in seen_ids:
                        continue
                    seen_ids.add(mid)
                    out.append(
                        {
                            "id": mid,
                            "repo_id": "",
                            "label": child.name,
                            "approx_size": "",
                            "approx_bytes": _dir_size_bytes(child),
                            "gated": False,
                            "recommended": False,
                            "multilingual": True,
                            "backend": "ctranslate2" if (child / "model.bin").is_file() else "transformers",
                            "notes": f"Local folder ({child.name})",
                            "path": str(child),
                            "ready": True,
                            "size_bytes": _dir_size_bytes(child),
                            "source": "local_path",
                            "download": None,
                        }
                    )

        if ov_path and not any(str(x.get("path") or "") == ov_path for x in out):
            p = Path(ov_path)
            if _is_whisper_dir_valid(p)[0]:
                out.append(
                    {
                        "id": f"whisper:local:{p.name}",
                        "repo_id": "",
                        "label": p.name,
                        "approx_size": "",
                        "approx_bytes": _dir_size_bytes(p),
                        "gated": False,
                        "recommended": False,
                        "multilingual": True,
                        "backend": "ctranslate2" if (p / "model.bin").is_file() else "transformers",
                        "notes": f"Override path ({p})",
                        "path": str(p),
                        "ready": True,
                        "size_bytes": _dir_size_bytes(p),
                        "source": "local_path",
                        "download": None,
                    }
                )
        return out

    def resolve_whisper_model(self, requested_id: str | None = None) -> tuple[str, Path | None]:
        """Resolves requested or configured Whisper model ID to an installed directory, or best installed fallback."""
        req = (requested_id or "").strip()
        if not req:
            try:
                if hasattr(self.runtime, "store") and self.runtime.store is not None:
                    with self.runtime.store_lock:
                        row = self.runtime.store.db.execute(
                            "SELECT value FROM satz_meta WHERE key = 'model_role_whisper'"
                        ).fetchone()
                        if row and row["value"]:
                            req = str(row["value"]).strip()
            except Exception:
                req = ""
        if not req:
            req = "whisper:Systran/faster-whisper-small"
        if req in ("whisper:none", "none", "disabled", "off"):
            return "whisper:none", None

        models = self.list_whisper_models()
        norm_req = req if req.startswith("whisper:") or req.startswith("cloud:") else f"whisper:{req}"
        if norm_req.startswith("cloud:"):
            return norm_req, None

        for m in models:
            if m["id"] == norm_req or m["repo_id"] == req or m["id"].endswith(f"/{req}") or m["label"].lower() == req.lower():
                if m.get("ready") and m.get("path"):
                    return str(m["id"]), Path(str(m["path"]))
                return str(m["id"]), None

        # Check explicit local directory override
        with self.lock:
            ov = str((self._data.get("overrides") or {}).get("whisper_path") or "").strip()
        if ov and _is_whisper_dir_valid(Path(ov))[0]:
            return norm_req, Path(ov)

        return norm_req, None

    def point_local_model(
        self,
        *,
        role_slot: str,
        raw_path: str,
        label: str = "",
        set_active: bool = False,
        trust_unverified: bool = False,
    ) -> dict[str, Any]:
        slot = (role_slot or "chat_llm").strip().lower()
        clean_raw = (raw_path or "").strip()
        if not clean_raw:
            return {"ok": False, "error": "Provide a local model path."}
        p = Path(clean_raw).expanduser().resolve()

        if slot in ("whisper", "speech", "stt"):
            if p.is_file():
                p = p.parent
            ok, err = _is_whisper_dir_valid(p)
            if not ok:
                return {"ok": False, "error": err}
            with self.lock:
                slug = re.sub(r"[^A-Za-z0-9._-]+", "-", p.name).strip("-") or "custom-whisper"
                model_id = f"whisper:local:{slug}"
                existing = [
                    e
                    for e in (self._data.get("whisper_models") or [])
                    if e.get("path") == str(p) or e.get("id") == model_id
                ]
                if existing and existing[0].get("path") != str(p):
                    model_id = f"{model_id}-{abs(hash(str(p))) % 10000}"
                self._data["whisper_models"] = [
                    e
                    for e in (self._data.get("whisper_models") or [])
                    if e.get("id") != model_id and e.get("path") != str(p)
                ]
                self._data["whisper_models"].append(
                    {
                        "id": model_id,
                        "label": (label or "").strip() or p.name,
                        "repo_id": "",
                        "path": str(p),
                        "source": "local_path",
                        "size_bytes": _dir_size_bytes(p),
                        "added_at": time.time(),
                    }
                )
                self._data["overrides"]["whisper_path"] = str(p)
                self._save_config()

            if set_active:
                self.runtime.update_model_management_config({"role_whisper": model_id})
            if hasattr(self.runtime, "whisper") and self.runtime.whisper is not None:
                self.runtime.whisper.unload_model()

            return {
                "ok": True,
                "slot": "whisper",
                "model_id": model_id,
                "path": str(p),
                "message": f"Linked local Whisper model '{model_id}' at {p}",
            }

        if slot in ("chat_llm", "gemma_override", "local_llm"):
            if p.is_file():
                p = p.parent
            ok, err = _is_hf_llm_dir_valid(p)
            if not ok:
                return {"ok": False, "error": err}
            has_st = any(f.is_file() for f in p.glob("*.safetensors"))
            if not has_st:
                for wf in sorted(p.iterdir()):
                    if wf.is_file() and wf.name.lower().endswith((".bin", ".pt", ".pth")):
                        try:
                            safe_torch_load(
                                wf,
                                map_location="cpu",
                                label=str(wf),
                                is_hash_trusted=self.is_checkpoint_hash_trusted,
                                verify_only=True,
                            )
                        except UntrustedCheckpointError as uce:
                            if trust_unverified:
                                self.trust_checkpoint_hash(uce.sha256, str(wf))
                            else:
                                return {
                                    "ok": False,
                                    "requires_trust_confirmation": True,
                                    "sha256": uce.sha256,
                                    "path": str(wf),
                                    "error": str(uce),
                                }
            with self.lock:
                if slot == "gemma_override":
                    self._data["overrides"]["chat_llm_path"] = str(p)
                    model_id = "gemma-4-e4b"
                else:
                    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", p.name).strip("-") or "custom-llm"
                    model_id = f"local:{slug}"
                    existing = [e for e in self._data["custom_llms"] if e.get("path") == str(p) or e.get("id") == model_id]
                    if existing and existing[0].get("path") != str(p):
                        model_id = f"{model_id}-{abs(hash(str(p))) % 10000}"
                    self._data["custom_llms"] = [
                        e for e in self._data["custom_llms"] if e.get("id") != model_id and e.get("path") != str(p)
                    ]
                    self._data["custom_llms"].append(
                        {
                            "id": model_id,
                            "label": (label or "").strip() or p.name,
                            "repo_id": "",
                            "path": str(p),
                            "source": "local_path",
                            "size_bytes": _dir_size_bytes(p),
                            "added_at": time.time(),
                        }
                    )
                self._save_config()

            if set_active:
                self.runtime.update_model_management_config(
                    {
                        "role_chat": model_id,
                        "role_news_planner": model_id,
                        "role_news_capture": model_id,
                        "role_news_analyzer": model_id,
                    }
                )
            elif slot == "gemma_override":
                self.runtime.gemma_model = None
                self.runtime.gemma_tok = None
                self.runtime.gemma_processor = None
                self.runtime._loaded_local_llm_dir = None

            return {
                "ok": True,
                "model_id": model_id,
                "path": str(p),
                "message": f"Linked local model '{model_id}' at {p}",
            }

        if slot in ("reader_hertz", "reader_planck", "brain_encoder"):
            target = _resolve_checkpoint_target(p)
            if target is None:
                return {
                    "ok": False,
                    "error": f"No readable checkpoint (.pt or manifest.json) found at {p}",
                }
            if target.suffix.lower() in (".pt", ".pth", ".bin") or target.name == "manifest.json":
                try:
                    load_sharded_or_pt(
                        target,
                        is_hash_trusted=self.is_checkpoint_hash_trusted,
                        require_shipped_allowlist=False,
                        verify_only=True,
                    )
                except UntrustedCheckpointError as uce:
                    if trust_unverified:
                        self.trust_checkpoint_hash(uce.sha256, str(target))
                    else:
                        return {
                            "ok": False,
                            "requires_trust_confirmation": True,
                            "sha256": uce.sha256,
                            "path": str(target),
                            "error": str(uce),
                        }
                except Exception as exc:
                    return {
                        "ok": False,
                        "error": f"Invalid or corrupted checkpoint {target}: {exc}",
                    }
            ov_key = (
                "hertz_reader_path"
                if slot == "reader_hertz"
                else "planck_reader_path"
                if slot == "reader_planck"
                else "planck13_encoder_path"
            )
            with self.lock:
                self._data["overrides"][ov_key] = str(target)
                self._save_config()

            # Reset cached readers/encoder so the newly pointed checkpoint takes effect immediately
            with self.runtime.model_lock:
                if slot == "reader_hertz":
                    self.runtime.readers.pop("hertz (reader)", None)
                    self.runtime.answerer = None
                elif slot == "reader_planck":
                    self.runtime.readers.pop("planck (reader)", None)
                    self.runtime.answerer = None
                elif slot == "brain_encoder" and getattr(self.runtime, "brain", None) is not None:
                    self.runtime.brain._encoder = None
                    self.runtime.brain._encoder_ready = False

            return {
                "ok": True,
                "slot": slot,
                "path": str(target),
                "message": f"Linked {slot} checkpoint: {target}",
            }

        return {"ok": False, "error": f"Unknown local model slot: {role_slot}"}

    def remove_local_model(
        self,
        *,
        model_id: str = "",
        role_slot: str = "",
        delete_files: bool = False,
    ) -> dict[str, Any]:
        mid = (model_id or "").strip()
        slot = (role_slot or "").strip().lower()
        removed_path = ""
        with self.lock:
            if slot:
                ov_map = {
                    "chat_llm": "chat_llm_path",
                    "gemma_override": "chat_llm_path",
                    "whisper": "whisper_path",
                    "speech": "whisper_path",
                    "stt": "whisper_path",
                    "reader_hertz": "hertz_reader_path",
                    "reader_planck": "planck_reader_path",
                    "brain_encoder": "planck13_encoder_path",
                    "planck_tokenizer": "planck_tokenizer_path",
                }
                ov_key = ov_map.get(slot)
                if not ov_key:
                    return {"ok": False, "error": f"Unknown slot: {role_slot}"}
                self._data["overrides"][ov_key] = ""
                self._save_config()
                with self.runtime.model_lock:
                    if slot in ("chat_llm", "gemma_override"):
                        self.runtime.gemma_model = None
                        self.runtime.gemma_tok = None
                        self.runtime.gemma_processor = None
                        self.runtime._loaded_local_llm_dir = None
                    elif slot in ("whisper", "speech", "stt"):
                        if hasattr(self.runtime, "whisper") and self.runtime.whisper is not None:
                            self.runtime.whisper.unload_model()
                    elif slot == "reader_hertz":
                        self.runtime.readers.pop("hertz (reader)", None)
                        self.runtime.answerer = None
                    elif slot == "reader_planck":
                        self.runtime.readers.pop("planck (reader)", None)
                        self.runtime.answerer = None
                    elif slot == "brain_encoder" and getattr(self.runtime, "brain", None) is not None:
                        self.runtime.brain._encoder = None
                return {"ok": True, "message": f"Reset {slot} to default."}

            if not mid:
                return {"ok": False, "error": "Provide model_id or role_slot."}
            is_whisper_remove = mid.startswith("whisper:") or any(
                (e.get("id") == mid or e.get("repo_id") == mid)
                for e in (self._data.get("whisper_models") or [])
            )
            if is_whisper_remove:
                kept_w: list[dict[str, Any]] = []
                for entry in self._data.get("whisper_models") or []:
                    if entry.get("id") == mid or entry.get("repo_id") == mid or f"whisper:{entry.get('repo_id')}" == mid:
                        removed_path = str(entry.get("path") or "")
                        continue
                    kept_w.append(entry)
                if not removed_path:
                    slug = mid.replace("whisper:", "", 1).replace("/", "--")
                    if (
                        not slug
                        or slug in (".", "..")
                        or ".." in slug
                        or "\\" in slug
                        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,180}", slug)
                    ):
                        return {"ok": False, "error": f"Invalid whisper model id: {mid}"}
                    whisper_root = self.whisper_dir.resolve()
                    cand_dir = (whisper_root / slug).resolve()
                    if cand_dir != whisper_root and cand_dir.parent == whisper_root and cand_dir.is_dir():
                        removed_path = str(cand_dir)
                if not removed_path:
                    return {"ok": False, "error": f"Whisper model not found: {mid}"}
                self._data["whisper_models"] = kept_w
                if str((self._data.get("overrides") or {}).get("whisper_path") or "") == removed_path:
                    self._data["overrides"]["whisper_path"] = ""
                self._save_config()
            else:
                kept: list[dict[str, Any]] = []
                for entry in self._data.get("custom_llms") or []:
                    if entry.get("id") == mid or entry.get("repo_id") == mid:
                        removed_path = str(entry.get("path") or "")
                        continue
                    kept.append(entry)
                if not removed_path:
                    return {"ok": False, "error": f"Local model not found: {mid}"}
                self._data["custom_llms"] = kept
                self._save_config()

        if delete_files and removed_path:
            try:
                rp = Path(removed_path).resolve()
                managed_root = self.models_dir.resolve()
                whisper_root = self.whisper_dir.resolve()
                if (
                    rp not in (managed_root, whisper_root)
                    and (managed_root in rp.parents or whisper_root in rp.parents)
                    and rp.exists()
                ):
                    shutil.rmtree(rp, ignore_errors=True)
            except Exception:
                pass

        if is_whisper_remove:
            if hasattr(self.runtime, "whisper") and self.runtime.whisper is not None:
                self.runtime.whisper.unload_model()
        else:
            # Unload if this model is currently resident in memory, and reset roles pointing at it back to default
            loaded_dir = getattr(self.runtime, "_loaded_local_llm_dir", None)
            if loaded_dir and removed_path and str(loaded_dir) == removed_path:
                with self.runtime.model_lock:
                    self.runtime.gemma_model = None
                    self.runtime.gemma_tok = None
                    self.runtime.gemma_processor = None
                    self.runtime._loaded_local_llm_dir = None
        with self.runtime.store_lock:
            self.runtime.store.db.execute(
                "DELETE FROM satz_meta WHERE key LIKE 'model_role_%' AND value = ?",
                (mid,),
            )
            self.runtime.store.db.commit()

        return {"ok": True, "removed": mid, "message": f"Removed local model {mid}."}

    def search_hf_models(self, query: str, token: str = "", limit: int = 8) -> dict[str, Any]:
        q = (query or "").strip()
        if not q:
            return {"ok": True, "results": list(HF_CURATED_CATALOG)}
        tok = self.resolve_hf_token(token)
        params = urllib.parse.urlencode(
            {
                "search": q,
                "filter": "transformers",
                "sort": "downloads",
                "direction": "-1",
                "limit": str(max(1, min(20, int(limit)))),
            }
        )
        url = f"https://huggingface.co/api/models?{params}"
        headers = {"Accept": "application/json", "User-Agent": "satz-browser/0.5"}
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=12.0) as resp:
                raw = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as exc:
            return {"ok": False, "error": f"Hugging Face search failed: {exc}", "results": []}

        results: list[dict[str, Any]] = []
        for item in raw if isinstance(raw, list) else []:
            rid = str(item.get("id") or item.get("modelId") or "").strip()
            if not rid or "/" not in rid:
                continue
            ptag = str(item.get("pipeline_tag") or "").lower()
            if ptag and ptag not in ("text-generation", "image-text-to-text", "text2text-generation"):
                continue
            results.append(
                {
                    "repo_id": rid,
                    "label": rid.split("/", 1)[-1],
                    "downloads": int(item.get("downloads") or 0),
                    "likes": int(item.get("likes") or 0),
                    "gated": bool(item.get("gated")),
                    "private": bool(item.get("private")),
                    "pipeline_tag": ptag or "text-generation",
                }
            )
        return {"ok": True, "results": results}

    def inspect_hf_repo(self, repo_id: str, token: str = "") -> dict[str, Any]:
        rid = (repo_id or "").strip()
        if not _HF_REPO_RE.match(rid):
            return {"ok": False, "error": "Enter a valid Hugging Face repo id like 'owner/model-name'."}
        tok = self.resolve_hf_token(token)
        url = f"https://huggingface.co/api/models/{urllib.parse.quote(rid, safe='/')}?blobs=true"
        headers = {"Accept": "application/json", "User-Agent": "satz-browser/0.5"}
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as he:
            if he.code in (401, 403):
                return {
                    "ok": False,
                    "error": f"Access denied ({he.code}) for {rid}. Accept the license on huggingface.co/{rid} and provide an HF token.",
                }
            if he.code == 404:
                return {"ok": False, "error": f"Repository not found on Hugging Face: {rid}"}
            return {"ok": False, "error": f"Hugging Face API error ({he.code}): {he.reason}"}
        except Exception as exc:
            return {"ok": False, "error": f"Failed to inspect {rid}: {exc}"}

        revision = str(data.get("sha") or "").strip()
        if not _HF_COMMIT_SHA_RE.match(revision):
            return {
                "ok": False,
                "error": f"Refusing unpinned Hugging Face repository {rid}: missing 40-char commit revision.",
            }
        siblings = data.get("siblings") or []
        files = _pick_hf_repo_files(siblings)
        for finfo in files:
            fn = str(finfo.get("path") or "").lower()
            if fn.endswith(_WEIGHT_EXTS) and not _SHA256_HEX_RE.match(str(finfo.get("sha256") or "")):
                return {
                    "ok": False,
                    "error": f"Missing SHA-256 digest for model weight file '{finfo.get('path')}' in {rid}.",
                }
        total_bytes = sum(f["size"] for f in files)
        return {
            "ok": True,
            "repo_id": rid,
            "revision": revision,
            "gated": bool(data.get("gated")),
            "private": bool(data.get("private")),
            "pipeline_tag": str(data.get("pipeline_tag") or ""),
            "file_count": len(files),
            "total_bytes": total_bytes,
            "files": files,
        }

    def start_hf_download(
        self,
        *,
        repo_id: str,
        token: str = "",
        target_dir: str = "",
        use_as_chat: bool = True,
        role_slot: str = "",
    ) -> dict[str, Any]:
        rid = (repo_id or "").strip()
        if not _HF_REPO_RE.match(rid):
            return {"ok": False, "error": "Enter a valid Hugging Face repo id like 'owner/model-name'."}

        is_whisper = (role_slot or "").strip().lower() in ("whisper", "speech", "stt") or _is_whisper_repo_id(rid)

        with self.lock:
            for dl in self._downloads.values():
                if dl.get("repo_id") == rid and dl.get("state") in ("queued", "downloading"):
                    return {"ok": True, "download": dict(dl), "already_running": True}

        inspected = self.inspect_hf_repo(rid, token=token)
        if not inspected.get("ok"):
            return inspected
        files: list[dict[str, Any]] = inspected.get("files") or []
        pinned_revision = str(inspected.get("revision") or "").strip()
        if not _HF_COMMIT_SHA_RE.match(pinned_revision):
            return {"ok": False, "error": f"Refusing unpinned download for {rid}."}
        if not files:
            return {"ok": False, "error": f"No downloadable model files found in {rid}."}
        has_config = any(f["path"] == "config.json" for f in files)
        has_ct2 = any(f["path"] == "model.bin" for f in files)
        if not has_config and not (is_whisper and has_ct2):
            return {"ok": False, "error": f"{rid} does not look like a Transformers or Whisper model (missing config.json)."}

        eff_tok = self.resolve_hf_token(token)
        if token.strip():
            self.save_hf_token(token.strip())

        slug = rid.replace("/", "--")
        base_parent = self.whisper_dir if is_whisper else self.models_dir
        dest_dir = Path(target_dir).expanduser().resolve() if target_dir.strip() else (base_parent / slug)
        dl_id = f"hfdl-{int(time.time() * 1000)}-{abs(hash(rid)) % 10000}"
        total_bytes = int(inspected.get("total_bytes") or 0)
        cancel_ev = threading.Event()
        job: dict[str, Any] = {
            "download_id": dl_id,
            "repo_id": rid,
            "revision": pinned_revision,
            "target_dir": str(dest_dir),
            "role_slot": "whisper" if is_whisper else "chat_llm",
            "state": "queued",
            "files_total": len(files),
            "files_done": 0,
            "current_file": "",
            "downloaded_bytes": 0,
            "total_bytes": total_bytes,
            "pct": 0.0,
            "speed_bps": 0.0,
            "error": "",
            "started_at": time.time(),
            "finished_at": 0.0,
            "use_as_chat": bool(use_as_chat),
            "model_id": "",
        }
        with self.lock:
            self._downloads[dl_id] = job
            self._cancel_events[dl_id] = cancel_ev

        t = threading.Thread(
            target=self._run_hf_download_worker,
            args=(dl_id, rid, pinned_revision, files, dest_dir, eff_tok, bool(use_as_chat), is_whisper, cancel_ev),
            daemon=True,
            name=f"hf-dl-{slug[:24]}",
        )
        t.start()
        return {"ok": True, "download": dict(job)}

    def _run_hf_download_worker(
        self,
        dl_id: str,
        repo_id: str,
        pinned_revision: str,
        files: list[dict[str, Any]],
        dest_dir: Path,
        hf_token: str,
        use_as_chat: bool,
        is_whisper: bool,
        cancel_ev: threading.Event,
    ) -> None:
        class _NoRedirectAuthHandler(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
                if new_req is not None:
                    parsed_new = urllib.parse.urlsplit(new_req.full_url)
                    if parsed_new.netloc.lower() != _HF_ALLOWED_HOST:
                        new_req.headers.pop("Authorization", None)
                        new_req.unredirected_hdrs.pop("Authorization", None)
                return new_req

        opener = urllib.request.build_opener(_NoRedirectAuthHandler())
        t0 = time.time()
        completed_bytes_before = 0
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            with self.lock:
                self._downloads[dl_id]["state"] = "downloading"

            for idx, finfo in enumerate(files):
                if cancel_ev.is_set():
                    with self.lock:
                        self._downloads[dl_id]["state"] = "cancelled"
                        self._downloads[dl_id]["error"] = "Cancelled by user."
                        self._downloads[dl_id]["finished_at"] = time.time()
                    return

                rel_name = finfo["path"]
                expected_sz = int(finfo.get("size") or 0)
                expected_sha256 = str(finfo.get("sha256") or "").strip().lower()
                expected_oid = str(finfo.get("oid") or "").strip().lower()
                out_file = (dest_dir / rel_name).resolve()
                if dest_dir.resolve() not in out_file.parents and out_file != dest_dir.resolve():
                    raise RuntimeError(f"Unsafe file path in repo: {rel_name}")
                out_file.parent.mkdir(parents=True, exist_ok=True)

                with self.lock:
                    self._downloads[dl_id]["current_file"] = rel_name

                if out_file.is_file() and expected_sz > 0 and out_file.stat().st_size == expected_sz:
                    existing_ok = True
                    if expected_sha256:
                        existing_ok = _file_sha256_hex(out_file) == expected_sha256
                    elif expected_oid:
                        existing_ok = _git_blob_sha1_hex(out_file) == expected_oid
                    if existing_ok:
                        completed_bytes_before += expected_sz
                        with self.lock:
                            self._downloads[dl_id]["files_done"] = idx + 1
                            self._downloads[dl_id]["downloaded_bytes"] = completed_bytes_before
                            tb = max(1, int(self._downloads[dl_id]["total_bytes"] or completed_bytes_before))
                            self._downloads[dl_id]["pct"] = min(100.0, round(100.0 * completed_bytes_before / tb, 1))
                        continue
                    out_file.unlink(missing_ok=True)

                part_file = out_file.with_name(out_file.name + ".part")
                existing_part = part_file.stat().st_size if part_file.is_file() else 0
                url = (
                    f"https://huggingface.co/{urllib.parse.quote(repo_id, safe='/')}"
                    f"/resolve/{urllib.parse.quote(pinned_revision, safe='')}/{urllib.parse.quote(rel_name, safe='/')}"
                )
                hdrs = {"User-Agent": "satz-browser/0.5"}
                if hf_token:
                    hdrs["Authorization"] = f"Bearer {hf_token}"
                if existing_part > 0:
                    hdrs["Range"] = f"bytes={existing_part}-"
                req = urllib.request.Request(url, headers=hdrs, method="GET")

                try:
                    resp = opener.open(req, timeout=30.0)
                except urllib.error.HTTPError as he:
                    if he.code in (401, 403):
                        raise RuntimeError(
                            f"Access denied ({he.code}) downloading {repo_id}. Accept its license on huggingface.co/{repo_id} and save a Hugging Face token in Settings."
                        ) from he
                    if he.code == 416 and part_file.is_file():
                        part_file.unlink(missing_ok=True)
                        existing_part = 0
                        hdrs.pop("Range", None)
                        resp = opener.open(urllib.request.Request(url, headers=hdrs, method="GET"), timeout=30.0)
                    else:
                        raise

                file_written = 0
                mode = "wb"
                if getattr(resp, "status", 200) == 206 and existing_part > 0:
                    mode = "ab"
                    file_written = existing_part

                with resp, open(part_file, mode) as fh:
                    while True:
                        if cancel_ev.is_set():
                            with self.lock:
                                self._downloads[dl_id]["state"] = "cancelled"
                                self._downloads[dl_id]["error"] = "Cancelled by user."
                                self._downloads[dl_id]["finished_at"] = time.time()
                            return
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        fh.write(chunk)
                        file_written += len(chunk)
                        total_done = completed_bytes_before + file_written
                        elapsed = max(0.2, time.time() - t0)
                        with self.lock:
                            tb = max(total_done, int(self._downloads[dl_id]["total_bytes"] or 0), 1)
                            self._downloads[dl_id]["downloaded_bytes"] = total_done
                            self._downloads[dl_id]["pct"] = min(99.9, round(100.0 * total_done / tb, 1))
                            self._downloads[dl_id]["speed_bps"] = round(total_done / elapsed, 1)

                if expected_sha256:
                    actual_sha = _file_sha256_hex(part_file)
                    if actual_sha != expected_sha256:
                        part_file.unlink(missing_ok=True)
                        raise RuntimeError(
                            f"SHA-256 verification failed for {rel_name}: expected {expected_sha256}, got {actual_sha}"
                        )
                elif expected_oid:
                    actual_oid = _git_blob_sha1_hex(part_file)
                    if actual_oid != expected_oid:
                        part_file.unlink(missing_ok=True)
                        raise RuntimeError(
                            f"Digest verification failed for {rel_name}: expected {expected_oid}, got {actual_oid}"
                        )

                part_file.replace(out_file)
                completed_bytes_before += file_written
                with self.lock:
                    self._downloads[dl_id]["files_done"] = idx + 1
                    self._downloads[dl_id]["downloaded_bytes"] = completed_bytes_before
                    tb = max(completed_bytes_before, int(self._downloads[dl_id]["total_bytes"] or 0), 1)
                    self._downloads[dl_id]["pct"] = min(100.0, round(100.0 * completed_bytes_before / tb, 1))

            from satz_passwords import atomic_write_text

            atomic_write_text(
                dest_dir / "pinned_revision.json",
                json.dumps(
                    {
                        "repo_id": repo_id,
                        "revision": pinned_revision,
                        "files": files,
                    },
                    indent=2,
                )
                + "\n",
                private=False,
            )

            if is_whisper:
                ok, err = _is_whisper_dir_valid(dest_dir)
                if not ok:
                    raise RuntimeError(err)
                model_id = f"whisper:{repo_id}"
                with self.lock:
                    self._data["whisper_models"] = [
                        e
                        for e in (self._data.get("whisper_models") or [])
                        if e.get("id") != model_id and e.get("path") != str(dest_dir)
                    ]
                    self._data["whisper_models"].append(
                        {
                            "id": model_id,
                            "label": repo_id.split("/", 1)[-1],
                            "repo_id": repo_id,
                            "path": str(dest_dir),
                            "source": "huggingface",
                            "size_bytes": _dir_size_bytes(dest_dir),
                            "added_at": time.time(),
                        }
                    )
                    self._save_config()
                if use_as_chat:
                    self.runtime.update_model_management_config({"role_whisper": model_id})
                if hasattr(self.runtime, "whisper") and self.runtime.whisper is not None:
                    self.runtime.whisper.unload_model()
            else:
                ok, err = _is_hf_llm_dir_valid(dest_dir)
                if not ok:
                    raise RuntimeError(err)

                is_gemma4 = "gemma-4-e4b" in repo_id.lower()
                model_id = "gemma-4-e4b" if is_gemma4 else f"local:{repo_id}"
                with self.lock:
                    if is_gemma4:
                        self._data["overrides"]["chat_llm_path"] = str(dest_dir)
                    self._data["custom_llms"] = [
                        e
                        for e in self._data.get("custom_llms", [])
                        if e.get("id") != model_id and e.get("path") != str(dest_dir)
                    ]
                    if not is_gemma4:
                        self._data["custom_llms"].append(
                            {
                                "id": model_id,
                                "label": repo_id.split("/", 1)[-1],
                                "repo_id": repo_id,
                                "path": str(dest_dir),
                                "source": "huggingface",
                                "size_bytes": _dir_size_bytes(dest_dir),
                                "added_at": time.time(),
                            }
                        )
                    self._save_config()

                if is_gemma4:
                    with self.runtime.model_lock:
                        self.runtime.gemma_model = None
                        self.runtime.gemma_tok = None
                        self.runtime.gemma_processor = None
                        self.runtime._loaded_local_llm_dir = None

                if use_as_chat:
                    self.runtime.update_model_management_config(
                        {
                            "role_chat": model_id,
                            "role_news_planner": model_id,
                            "role_news_capture": model_id,
                            "role_news_analyzer": model_id,
                        }
                    )

            with self.lock:
                self._downloads[dl_id]["state"] = "completed"
                self._downloads[dl_id]["pct"] = 100.0
                self._downloads[dl_id]["current_file"] = ""
                self._downloads[dl_id]["model_id"] = model_id
                self._downloads[dl_id]["finished_at"] = time.time()
        except Exception as exc:
            with self.lock:
                self._downloads[dl_id]["state"] = "error"
                self._downloads[dl_id]["error"] = str(exc)
                self._downloads[dl_id]["finished_at"] = time.time()

    def cancel_hf_download(self, download_id: str) -> dict[str, Any]:
        dl_id = (download_id or "").strip()
        with self.lock:
            ev = self._cancel_events.get(dl_id)
            if ev is None:
                return {"ok": False, "error": f"Download not found: {dl_id}"}
            ev.set()
            if dl_id in self._downloads and self._downloads[dl_id].get("state") in ("queued", "downloading"):
                self._downloads[dl_id]["state"] = "cancelled"
                self._downloads[dl_id]["error"] = "Cancelled by user."
        return {"ok": True, "download_id": dl_id}

    def list_hf_downloads(self) -> list[dict[str, Any]]:
        with self.lock:
            items = [dict(v) for v in self._downloads.values()]
        items.sort(key=lambda x: float(x.get("started_at") or 0.0), reverse=True)
        return items[:20]

    def get_snapshot(self) -> dict[str, Any]:
        tok = self.resolve_hf_token()
        with self.lock:
            overrides = dict(self._data.get("overrides") or {})
        gemma_dir = self.resolve_chat_llm_dir("gemma-4-e4b")
        gemma_ready = _is_hf_llm_dir_valid(gemma_dir)[0]
        planck_ckpt, planck_source = self.resolve_planck_reader_ckpt()
        enc_ckpt, _enc_tok, enc_source = self.resolve_planck13_encoder()
        hertz_ckpt = self.resolve_hertz_reader_ckpt()
        whisper_id, whisper_path = self.resolve_whisper_model()
        return {
            "models_dir": str(self.models_dir),
            "whisper_dir": str(self.whisper_dir),
            "whisper_model_id": whisper_id,
            "whisper_ready": whisper_path is not None and whisper_path.exists(),
            "whisper_catalog": self.list_whisper_models(),
            "gemma_path": str(gemma_dir),
            "gemma_ready": gemma_ready,
            "local_llm_ready": self.first_ready_local_llm_id() is not None,
            "planck_reader_source": planck_source,
            "planck_reader_path": str(planck_ckpt or ""),
            "planck13_source": enc_source,
            "planck13_path": str(enc_ckpt or ""),
            "hertz_reader_path": str(hertz_ckpt or ""),
            "hertz_ready": bool(hertz_ckpt and hertz_ckpt.exists()),
            "custom_llms": self.list_custom_llms(),
            "overrides": overrides,
            "hf_catalog": list(HF_CURATED_CATALOG),
            "hf_token_configured": bool(tok),
            "hf_token_masked": _mask_secret(tok),
            "downloads": self.list_hf_downloads(),
        }
