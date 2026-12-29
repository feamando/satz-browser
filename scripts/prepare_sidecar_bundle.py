#!/usr/bin/env python3
"""Stage clean sidecar/ sources, shipped Planck weights, and a relocatable
Python 3.12 runtime into src-tauri/target/staged-resources/ for Tauri bundling.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SIDECAR_SRC = REPO_ROOT / "sidecar"
DOCS_EVALS_SRC = REPO_ROOT / "docs" / "evals"
DEFAULT_STAGE_DIR = REPO_ROOT / "src-tauri" / "target" / "staged-resources"
REQ_FILE = SIDECAR_SRC / "requirements-runtime.txt"
REQ_LOCK_FILE = SIDECAR_SRC / "requirements-runtime.lock"
REQ_WIN_CPU_LOCK_FILE = SIDECAR_SRC / "requirements-runtime-win-cpu.lock"

_SKIP_DIR_NAMES = {"__pycache__", ".pytest_cache", ".git", ".mypy_cache"}
_SIDECAR_SUBDIRS = ("satz_tools", "planck_vendor", "models", "config", "data")
_SIDECAR_EXTRA_FILES = ("news_registry_overlay.json", "requirements.txt", "requirements-runtime.txt")
_MODEL_WEIGHT_EXTS = (".pt", ".pth", ".bin", ".safetensors", ".gguf", ".ckpt", ".onnx", ".tflite")
_MAX_PLANCK_SHARD_BYTES = 90 * 1024 * 1024


def _normalize_dist_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _parse_top_level_requirements(req_path: Path) -> list[tuple[str, str]]:
    """Return normalized `(package_name, specifier_text)` pairs from `requirements-runtime.txt`."""
    parsed: list[tuple[str, str]] = []
    for raw in req_path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(.*)$", line)
        if not m:
            raise RuntimeError(f"Unrecognized requirement line in {req_path}: {line!r}")
        parsed.append((_normalize_dist_name(m.group(1)), m.group(2).strip()))
    return parsed


def _parse_hashed_lockfile(lock_path: Path) -> tuple[str, dict[str, tuple[str, list[str]]]]:
    """
    Parse a compiled lockfile returning `(inputs_sha256, {norm_name: (version, [sha256_hashes])})`.
    Refuses unpinned entries, URL/VCS requirements, or entries without SHA-256 hashes.
    """
    if not lock_path.is_file():
        raise RuntimeError(f"Missing runtime lockfile: {lock_path}")
    raw_lines = lock_path.read_text(encoding="utf-8").splitlines()
    inputs_sha = ""
    joined_entries: list[str] = []
    buf = ""
    for line in raw_lines:
        stripped = line.strip()
        if stripped.startswith("# inputs-sha256:") and not inputs_sha:
            inputs_sha = stripped.split(":", 1)[1].strip().lower()
        if not stripped or stripped.startswith("#"):
            if buf:
                joined_entries.append(buf.strip())
                buf = ""
            continue
        # Strip inline `# via ...` comments while keeping line continuations.
        code_part = line.split(" #", 1)[0].rstrip()
        if code_part.endswith("\\"):
            buf += " " + code_part[:-1].strip()
        else:
            buf += " " + code_part.strip()
            joined_entries.append(buf.strip())
            buf = ""
    if buf.strip():
        joined_entries.append(buf.strip())

    locked: dict[str, tuple[str, list[str]]] = {}
    for entry in joined_entries:
        if any(bad in entry for bad in ("git+", "http://", "https://", "file:", " -e ", "@")):
            raise RuntimeError(f"Unsupported URL or editable entry in {lock_path}: {entry[:120]}")
        tokens = entry.split()
        if not tokens:
            continue
        pkg_spec = tokens[0].rstrip(";")
        if ";" in tokens[0]:
            pkg_spec = tokens[0].split(";", 1)[0]
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9.+!_-]+)$", pkg_spec)
        if not m:
            raise RuntimeError(f"Lock entry must use exact == version pin in {lock_path}: {entry[:120]}")
        norm_name = _normalize_dist_name(m.group(1))
        version_str = m.group(2)
        hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})", entry, flags=re.I)
        if not hashes:
            raise RuntimeError(f"Lock entry missing --hash=sha256 digest in {lock_path}: {pkg_spec}")
        locked[norm_name] = (version_str, hashes)
    if not locked:
        raise RuntimeError(f"Lockfile contains no locked packages: {lock_path}")
    return inputs_sha, locked


def verify_runtime_lockfiles(
    req_file: Path = REQ_FILE,
    lock_files: tuple[Path, ...] = (REQ_LOCK_FILE, REQ_WIN_CPU_LOCK_FILE),
) -> dict[str, Any]:
    """
    Verify that every hashed lockfile matches `requirements-runtime.txt` (`# inputs-sha256`),
    pins exact package versions satisfying all input specifiers, and carries `--hash=sha256`.
    """
    try:
        from packaging.specifiers import SpecifierSet
        from packaging.version import Version
    except ImportError:
        SpecifierSet = None
        Version = None

    if not req_file.is_file():
        raise RuntimeError(f"Missing runtime requirements file: {req_file}")
    # Normalize CRLF -> LF so Windows Git checkouts match LF lockfile input hashes.
    expected_sha = hashlib.sha256(req_file.read_bytes().replace(b"\r\n", b"\n")).hexdigest().lower()
    reqs = _parse_top_level_requirements(req_file)
    report: dict[str, int] = {}

    for lf in lock_files:
        inputs_sha, locked = _parse_hashed_lockfile(lf)
        if inputs_sha != expected_sha:
            raise RuntimeError(
                f"Stale lockfile {lf.name}: # inputs-sha256 ({inputs_sha or 'missing'}) != "
                f"{req_file.name} sha256 ({expected_sha}). Recompile lockfiles with uv pip compile --generate-hashes."
            )
        for pkg_name, spec_text in reqs:
            if pkg_name not in locked:
                raise RuntimeError(f"Package {pkg_name!r} from {req_file.name} missing in {lf.name}")
            ver_str, _ = locked[pkg_name]
            if spec_text and SpecifierSet is not None and Version is not None:
                base_ver = ver_str.split("+", 1)[0]
                if not SpecifierSet(spec_text).contains(Version(base_ver), prereleases=True):
                    raise RuntimeError(
                        f"Locked version {pkg_name}=={ver_str} in {lf.name} violates {spec_text!r}"
                    )
        report[lf.name] = len(locked)
    return {"ok": True, "inputs_sha256": expected_sha, "locks": report}


def _parse_requirements(req_path: Path) -> tuple[list[str], list[str]]:
    torch_reqs: list[str] = []
    other_reqs: list[str] = []
    for raw in req_path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.lower().startswith("torch"):
            torch_reqs.append(line)
        else:
            other_reqs.append(line)
    return torch_reqs, other_reqs


def _is_model_weight_filename(name: str) -> bool:
    low = name.lower()
    if ".pt.part" in low:
        return True
    return low.endswith(_MODEL_WEIGHT_EXTS)


def _ignore_sidecar_entries_collecting(skipped: list[str]):
    def _ignore(cur_dir: str, names: list[str]) -> set[str]:
        ignored: set[str] = set()
        for n in names:
            if n in _SKIP_DIR_NAMES or n.endswith((".pyc", ".pyo")) or n.startswith("test_"):
                ignored.add(n)
                continue
            p = Path(cur_dir) / n
            if p.is_file() and _is_model_weight_filename(n):
                ignored.add(n)
                skipped.append(str(p))
        return ignored

    return _ignore


def _ignore_sidecar_entries(_dir: str, names: list[str]) -> set[str]:
    ignored: set[str] = set()
    for n in names:
        if n in _SKIP_DIR_NAMES or n.endswith((".pyc", ".pyo")) or n.startswith("test_"):
            ignored.add(n)
    return ignored


def _verify_staged_planck_manifests(planck_dest: Path) -> None:
    if not planck_dest.is_dir():
        return
    for manifest_path in sorted(planck_dest.rglob("manifest.json")):
        import json as _json

        meta = _json.loads(manifest_path.read_text(encoding="utf-8"))
        parts = [manifest_path.parent / str(p) for p in (meta.get("parts") or [])]
        if not parts:
            raise RuntimeError(f"Invalid Planck manifest with no parts: {manifest_path}")
        h = hashlib.sha256()
        for part in parts:
            if not part.is_file():
                raise RuntimeError(f"Missing Planck shard: {part}")
            sz = part.stat().st_size
            if sz >= _MAX_PLANCK_SHARD_BYTES:
                raise RuntimeError(f"Planck shard exceeds 90 MB bundle limit ({sz} bytes): {part}")
            h.update(part.read_bytes())
        expected = str(meta.get("sha256") or "").strip().lower()
        if expected and h.hexdigest().lower() != expected:
            raise RuntimeError(f"Planck shard digest mismatch in {manifest_path}")


def stage_sidecar_with_report(
    out_dir: Path,
    *,
    sidecar_src: Path | None = None,
) -> dict[str, Any]:
    src_root = (sidecar_src or SIDECAR_SRC).resolve()
    dest = out_dir / "sidecar"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    skipped_models: list[str] = []

    for py_file in sorted(src_root.glob("*.py")):
        if py_file.name.startswith("test_"):
            continue
        shutil.copy2(py_file, dest / py_file.name)

    for top_item in sorted(src_root.iterdir()):
        if top_item.is_file() and _is_model_weight_filename(top_item.name):
            skipped_models.append(top_item.name)

    for fname in _SIDECAR_EXTRA_FILES:
        src = src_root / fname
        if src.is_file():
            shutil.copy2(src, dest / fname)

    for sub in _SIDECAR_SUBDIRS:
        src_sub = src_root / sub
        if src_sub.is_dir():
            if sub == "models":
                # Omit downloadable/custom LLM/Whisper/GGUF models from bundles; count skipped items.
                for item in sorted(src_sub.iterdir()):
                    if item.name == "planck":
                        continue
                    skipped_models.append(f"models/{item.name}")
                planck_src = src_sub / "planck"
                if planck_src.is_dir():
                    shutil.copytree(
                        planck_src,
                        dest / "models" / "planck",
                        ignore=_ignore_sidecar_entries,
                    )
                    _verify_staged_planck_manifests(dest / "models" / "planck")
            else:
                shutil.copytree(
                    src_sub,
                    dest / sub,
                    ignore=_ignore_sidecar_entries_collecting(skipped_models),
                )

    evals_dest = out_dir / "docs" / "evals"
    if evals_dest.exists():
        shutil.rmtree(evals_dest)
    evals_dest.mkdir(parents=True, exist_ok=True)
    if DOCS_EVALS_SRC.is_dir():
        readme_src = DOCS_EVALS_SRC / "README.md"
        if readme_src.is_file():
            shutil.copy2(readme_src, evals_dest / "README.md")
        for eval_json in sorted(DOCS_EVALS_SRC.glob("eval_*.json")):
            if eval_json.is_file():
                shutil.copy2(eval_json, evals_dest / eval_json.name)

    print(
        f"[stage] sidecar staged at {dest} (omitted {len(skipped_models)} non-shipped model item(s))",
        flush=True,
    )
    return {
        "dest": dest,
        "skipped_model_count": len(skipped_models),
        "skipped_models": skipped_models,
    }


def stage_sidecar(out_dir: Path) -> Path:
    return Path(stage_sidecar_with_report(out_dir)["dest"])


def _find_uv() -> str:
    uv_bin = shutil.which("uv")
    if uv_bin:
        return uv_bin
    for cand in (
        Path.home() / ".local" / "bin" / "uv",
        Path.home() / ".cargo" / "bin" / "uv",
        Path.home() / ".local" / "bin" / "uv.exe",
    ):
        if cand.is_file():
            return str(cand)
    raise RuntimeError(
        "uv CLI not found on PATH. Install uv (https://docs.astral.sh/uv/) to stage relocatable Python 3.12."
    )


def _staged_python_exe(py_root: Path) -> Path:
    if sys.platform == "win32":
        return py_root / "python.exe"
    for rel in ("bin/python3", "bin/python3.12", "bin/python"):
        cand = py_root / rel
        if cand.exists():
            return cand
    return py_root / "bin" / "python3"


_LAST_VERIFY_FAILURE = ""

# Probe run inside the staged interpreter for the v0.48 Brain graph store
# (sidecar/satz_brain_store.py). Prints "OK ..." or "MISSING <feature>" and exits non-zero.
_BRAIN_STORE_CAPABILITY_CHECK = r"""
import os, sqlite3, sys, tempfile
def fail(name):
    print("MISSING " + name)
    sys.exit(3)
ver = tuple(int(p) for p in sqlite3.sqlite_version.split(".")[:3])
if ver < (3, 38, 0):
    fail("sqlite>=3.38 (found " + sqlite3.sqlite_version + ")")
con = sqlite3.connect(":memory:")
for tok, feature in (("unicode61 remove_diacritics 2", "fts5_unicode61"), ("trigram", "fts5_trigram")):
    try:
        con.execute("CREATE VIRTUAL TABLE t_%s USING fts5(a, tokenize='%s')" % (feature, tok))
    except sqlite3.Error:
        fail("fts5" if feature == "fts5_unicode61" else feature)
try:
    if con.execute("SELECT json_extract('{\"a\": 1}', '$.a')").fetchone()[0] != 1:
        fail("json1")
except sqlite3.Error:
    fail("json1")
con.close()
tmp = tempfile.mkdtemp(prefix="satz-cap-")
try:
    wal_con = sqlite3.connect(os.path.join(tmp, "probe.sqlite"))
    mode = str(wal_con.execute("PRAGMA journal_mode=WAL").fetchone()[0]).lower()
    wal_con.execute("CREATE TABLE x (a)")
    wal_con.commit()
    wal_con.close()
    if mode != "wal":
        fail("wal")
except sqlite3.Error:
    fail("wal")
try:
    import yaml
    yaml.CSafeLoader
except Exception:
    fail("yaml.CSafeLoader")
print("OK sqlite " + sqlite3.sqlite_version)
"""


def _verify_staged_python(py_exe: Path) -> bool:
    if not py_exe.is_file():
        return False
    check_code = (
        "import torch, transformers, sentencepiece, safetensors, huggingface_hub, "
        "cryptography, argon2, keyring, yaml, httpx, requests, lxml, trafilatura, "
        "ddgs, PIL, sklearn, numpy, nh3; print('OK', torch.__version__)"
    )
    global _LAST_VERIFY_FAILURE
    _LAST_VERIFY_FAILURE = ""
    check_env = {**os.environ, "PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1"}
    proc = subprocess.run(
        [str(py_exe), "-I", "-c", check_code],
        capture_output=True,
        text=True,
        env=check_env,
    )
    if proc.returncode != 0:
        _LAST_VERIFY_FAILURE = "import check failed"
        print(f"[stage] runtime check failed: {proc.stderr.strip()}", flush=True)
        return False
    print(f"[stage] runtime check passed: {proc.stdout.strip()}", flush=True)
    cap = subprocess.run(
        [str(py_exe), "-I", "-c", _BRAIN_STORE_CAPABILITY_CHECK],
        capture_output=True,
        text=True,
        env=check_env,
    )
    out = (cap.stdout or "").strip()
    if cap.returncode == 0 and out.startswith("OK"):
        print(f"[stage] brain store capability check passed: {out}", flush=True)
        return True
    missing = ""
    for line in out.splitlines():
        if line.startswith("MISSING "):
            missing = line[len("MISSING "):].strip()
    if not missing:
        missing = "capability probe crashed: " + ((cap.stderr or "").strip().splitlines() or ["unknown"])[-1]
    _LAST_VERIFY_FAILURE = f"brain store capability missing: {missing}"
    print(
        f"[stage] runtime check failed: staged Python lacks a Brain graph store requirement ({missing}). "
        "Need SQLite >= 3.38 with FTS5 (unicode61, trigram), JSON1, WAL and PyYAML CSafeLoader.",
        flush=True,
    )
    return False


def _slim_python_tree(py_root: Path) -> None:
    if sys.platform == "win32":
        stdlib_root = py_root / "Lib"
        prune_dirs = [
            stdlib_root / "test",
            stdlib_root / "idlelib",
            stdlib_root / "tkinter",
            stdlib_root / "turtledemo",
            stdlib_root / "ensurepip",
            py_root / "tcl",
        ]
    else:
        py_lib = next(iter(sorted((py_root / "lib").glob("python3.*"))), py_root / "lib" / "python3.12")
        prune_dirs = [
            py_lib / "test",
            py_lib / "idlelib",
            py_lib / "tkinter",
            py_lib / "turtledemo",
            py_lib / "ensurepip",
            py_root / "share",
        ]
    for d in prune_dirs:
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
    for cache_dir in py_root.rglob("__pycache__"):
        if cache_dir.is_dir():
            shutil.rmtree(cache_dir, ignore_errors=True)


def stage_python_runtime(
    out_dir: Path,
    *,
    cuda: bool = False,
    force: bool = False,
    slim: bool = True,
) -> Path:
    verify_runtime_lockfiles()
    lock_file = REQ_WIN_CPU_LOCK_FILE if (sys.platform == "win32" and not cuda) else REQ_LOCK_FILE
    py_root = out_dir / "python-runtime"
    req_hash = hashlib.sha256(REQ_FILE.read_bytes()).hexdigest()[:8]
    lock_hash = hashlib.sha256(lock_file.read_bytes()).hexdigest()[:8]
    stamp_val = f"standalone-v3-{sys.platform}-{platform.machine().lower()}-{'cuda' if cuda else 'cpu'}-{req_hash}-{lock_hash}"
    stamp_file = py_root / ".satz_runtime_stamp"

    staged_py = _staged_python_exe(py_root)
    if (
        not force
        and stamp_file.is_file()
        and stamp_file.read_text(encoding="utf-8").strip() == stamp_val
        and _verify_staged_python(staged_py)
    ):
        print(f"[stage] reusing cached python-runtime ({stamp_val})", flush=True)
        return py_root

    uv = _find_uv()
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("VIRTUAL_ENV", "CONDA_PREFIX", "UV_PROJECT", "UV_PROJECT_ENVIRONMENT")
    }
    print("[stage] ensuring relocatable Python 3.12 via uv...", flush=True)
    subprocess.run([uv, "python", "install", "3.12", "--managed-python"], env=clean_env, check=True)
    find_proc = subprocess.run(
        [uv, "python", "find", "3.12", "--managed-python", "--no-project"],
        cwd=tempfile.gettempdir(),
        env=clean_env,
        capture_output=True,
        text=True,
        check=True,
    )
    src_py = Path(find_proc.stdout.strip())
    if src_py.is_symlink():
        src_py = src_py.resolve()
    src_root = src_py.parent if sys.platform == "win32" else src_py.parent.parent
    if (src_root / "pyvenv.cfg").is_file():
        raise RuntimeError(f"Refusing to stage virtualenv instead of standalone Python: {src_root}")
    if not src_root.is_dir():
        raise RuntimeError(f"Managed Python root does not exist: {src_root}")

    tmp_root = out_dir / "python-runtime.staging"
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    print(f"[stage] copying standalone Python from {src_root} -> {tmp_root}", flush=True)
    shutil.copytree(src_root, tmp_root, symlinks=(sys.platform != "win32"))
    for em in tmp_root.rglob("EXTERNALLY-MANAGED"):
        em.unlink(missing_ok=True)

    staged_py_tmp = _staged_python_exe(tmp_root)
    cmd_install = [
        uv,
        "pip",
        "install",
        "--python",
        str(staged_py_tmp),
        "--break-system-packages",
        "--no-cache",
        "--require-hashes",
        "-r",
        str(lock_file),
    ]
    if sys.platform == "win32" and not cuda:
        # PyTorch CPU index hosts stale mirrors of PyPI packages (e.g. certifi); require-hashes still enforces exact SHA-256 verification.
        cmd_install.extend(["--index-strategy", "unsafe-best-match", "--extra-index-url", "https://download.pytorch.org/whl/cpu"])
    print(f"[stage] installing hashed runtime packages from {lock_file.name}...", flush=True)
    subprocess.run(cmd_install, check=True)

    if slim:
        _slim_python_tree(tmp_root)

    if not _verify_staged_python(staged_py_tmp):
        raise RuntimeError(
            "Staged python-runtime failed verification: " + (_LAST_VERIFY_FAILURE or "import check failed") + "."
        )

    (tmp_root / ".satz_runtime_stamp").write_text(stamp_val + "\n", encoding="utf-8")
    if py_root.exists():
        shutil.rmtree(py_root)
    tmp_root.replace(py_root)
    print(f"[stage] python-runtime ready at {py_root}", flush=True)
    return py_root


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare staged sidecar & relocatable Python for Tauri bundle.")
    parser.add_argument("--out", default=str(DEFAULT_STAGE_DIR), help="Staging output root directory.")
    parser.add_argument("--sidecar-only", action="store_true", help="Only restage sidecar/ scripts & models.")
    parser.add_argument("--force-python", action="store_true", help="Rebuild python-runtime even if stamp matches.")
    parser.add_argument("--cuda", action="store_true", help="Use default/CUDA PyTorch wheel on Windows instead of CPU.")
    parser.add_argument("--no-slim", action="store_true", help="Keep stdlib test/tk folders & __pycache__.")
    parser.add_argument("--check-locks", action="store_true", help="Verify hashed runtime lockfiles are current and exit.")
    args = parser.parse_args()

    if args.check_locks:
        res = verify_runtime_lockfiles()
        print(f"[stage] lockfiles verified: {res['locks']}", flush=True)
        return 0

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stage_sidecar(out_dir)
    if not args.sidecar_only:
        stage_python_runtime(
            out_dir,
            cuda=bool(args.cuda),
            force=bool(args.force_python),
            slim=not bool(args.no_slim),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
