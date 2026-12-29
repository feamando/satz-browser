#!/usr/bin/env python3
"""Release smoke test for a built macOS bundle (v0.48 / 0.7.13): runs the bundle's own python-runtime + sidecar.

Isolated: a temporary app-data folder (`--store` in a temp dir), in-memory keyring, no news sync, its own port; the
user's running app and real data are never touched. Synthetic data only; prints checks and counts.

Phase 1 (graph store off): create a profile and a legacy Brain (entities + notes), stop.
Phase 2 (shipped default, store on): unlock, expect the one-time migration, then check the store backend, notes
privacy (passport note never linked, Private toggle), bug-report Brain section, and the build-time SQLite features.
Usage: .venv/bin/python scripts/smoke_bundle_brain.py [--app src-tauri/target/release/bundle/macos/satz.app]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOKEN = "smoke-" + os.urandom(8).hex()
FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'} {name}{(' :: ' + detail) if detail else ''}")
    if not ok:
        FAILS.append(name)


def start(app: Path, data: Path, env_extra: dict[str, str]) -> tuple[subprocess.Popen, int]:
    py = app / "Contents/Resources/python-runtime/bin/python3"
    sc = app / "Contents/Resources/sidecar/satz_models.py"
    env = {**os.environ, "SATZ_MEMORY_KEYRING": "1", "SATZ_DISABLE_AUTO_NEWS_SYNC": "1", **env_extra}
    env.pop("SATZ_BRAIN_BACKEND", None)
    proc = subprocess.Popen(
        [str(py), str(sc), "--port", "0", "--secrets-stdin", "--no-preload-gemma", "--store", str(data / "planck_store.sqlite")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, cwd=str(data),
    )
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps({"auth_token": TOKEN}) + "\n")
    proc.stdin.flush()
    deadline = time.time() + 120
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        if line.startswith("[satz-sidecar-ready]"):
            return proc, int(json.loads(line.split("]", 1)[1])["port"])
    proc.kill()
    raise RuntimeError("sidecar did not become ready")


def call(port: int, path: str, payload: dict | None = None, timeout: float = 60.0) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=None if payload is None else json.dumps(payload).encode("utf-8"),
        headers={"X-Satz-Token": TOKEN, "Content-Type": "application/json"},
        method="GET" if payload is None else "POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {}
        return {"ok": False, "http_status": exc.code, **(body if isinstance(body, dict) else {})}


def stop(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        proc.kill()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default=str(REPO_ROOT / "src-tauri/target/release/bundle/macos/satz.app"))
    args = ap.parse_args()
    app = Path(args.app).resolve()
    data = Path(tempfile.mkdtemp(prefix="satz_smoke_"))
    pin = "482913"
    try:
        # Bundled runtime capabilities (the same probe the build gate runs).
        py = app / "Contents/Resources/python-runtime/bin/python3"
        cap = subprocess.run(
            [str(py), "-c", "import sys; sys.path.insert(0, %r); import satz_brain_store as s, json; print(json.dumps(s.capability_check()))"
             % str(app / "Contents/Resources/sidecar")], capture_output=True, text=True, timeout=60,
        )
        capd = json.loads(cap.stdout.strip().splitlines()[-1]) if cap.returncode == 0 and cap.stdout.strip() else {}
        check("bundled runtime capabilities", bool(capd.get("ok")), json.dumps({k: capd.get(k) for k in ("sqlite_version", "fts5", "trigram", "json1", "wal", "yaml_c_loader")}))

        # One sidecar process (the in-memory keyring keeps the device key only within a process).
        proc, port = start(app, data, {})
        h = call(port, "/health")
        check("sidecar version", h.get("version") == "0.7.13", str(h.get("version")))
        created = call(port, "/profile/create", {"name": "Smoke User", "pin": pin})
        check("profile created", created.get("ok", True) is not False, str(created.get("error") or "")[:120])
        plist = call(port, "/profile/status").get("profiles") or []
        pid = str(plist[0].get("id")) if plist else ""
        b0 = call(port, "/health").get("brain") or {}
        check("new profile starts on the store", b0.get("backend") == "store", json.dumps((b0.get("migration") or {}).get("last") or {})[:160])
        lk = call(port, "/profile/lock", {})
        check("lock", lk.get("ok", True) is not False)

        # While locked: replace the Brain with a legacy one written by the bundle's own runtime.
        brain_dir = next((data / "profiles").glob("*/brain"))
        for f in list(brain_dir.glob("brain_graph.sqlite*")) + [brain_dir / ".migration_state.json"]:
            if f.exists():
                f.unlink()
        gen = (
            "import sys; sys.path[:0]=[%r, %r]\n"
            "from pathlib import Path\nfrom satz_brain import SatzBrain\n"
            "b = SatzBrain(Path(%r), locked=False, backend='legacy')\n"
            "for i in range(25): b.upsert_entity(entity_type='person', name=f'Smoke Person {i}', summary=f'Synthetic person {i}.', actor='smoke')\n"
            "b.upsert_entity(entity_type='organization', name='Smoke Org', summary='Synthetic org.', relationships=[{'type': 'employs', 'target': '[[Smoke Person 1]]'}], actor='smoke')\n"
            "print(len(b._load_registry()['entities']))\n"
        ) % (str(app / "Contents/Resources/sidecar"), str(app / "Contents/Resources/sidecar/planck_vendor"), str(brain_dir))
        g = subprocess.run([str(py), "-c", gen], capture_output=True, text=True, timeout=120, env={**os.environ, "SATZ_MEMORY_KEYRING": "1"})
        n_legacy = int((g.stdout.strip().splitlines() or ["0"])[-1]) if g.returncode == 0 else 0
        check("legacy Brain written by the bundled runtime", n_legacy >= 26, f"entities={n_legacy} {g.stderr.strip()[-160:] if g.returncode else ''}")

        # Unlock through the real HTTP path: the one-time migration runs here.
        t0 = time.perf_counter()
        un = call(port, "/profile/unlock", {"profile_id": pid, "pin": pin}, timeout=120)
        check("unlock", bool(un.get("ok")), f"{(time.perf_counter() - t0) * 1000:.0f} ms {'' if un.get('ok') else str(un.get('error'))[:160]}")
        brain = call(port, "/health").get("brain") or {}
        mig = brain.get("migration") or {}
        check("phase2 backend store after migration", brain.get("backend") == "store", json.dumps(mig.get("last") or {})[:200])
        check("phase2 migration state done", mig.get("state") == "done")
        ents = int((brain.get("store") or {}).get("entities") or 0)
        check("phase2 entities migrated", ents >= n_legacy and n_legacy > 0, f"entities={ents} legacy={n_legacy}")
        rel = call(port, "/brain/entity/relationships?slug=smoke-org&direction=out")
        check("phase2 typed relationship", any(r.get("type") == "employs" for r in rel.get("relationships") or []), json.dumps([r.get("type") for r in rel.get("relationships") or []]))

        # Notes privacy on the bundled build.
        passport = call(port, "/notes/v2/save", {"title": "Passports", "kind": "note", "schema_version": 2,
                                                  "blocks": [{"type": "text", "text": "Passport numbers:\nAnna C01X00T47\nBen X1234567"}]})
        movies = call(port, "/notes/v2/save", {"title": "Movies to Watch", "kind": "note", "schema_version": 2, "tags": ["fun"],
                                                "blocks": [{"type": "text", "text": "Movies to watch: Dune, Arrival, Heat."}]})
        pnid = (passport.get("note") or {}).get("note_id", "")
        mnid = (movies.get("note") or {}).get("note_id", "")
        pc = call(port, f"/notes/v2/connections?id={pnid}")
        check("passport note never linked", pc.get("related") == [] and pc.get("related_suppressed") == "sensitive", json.dumps(pc.get("related_suppressed")))
        mc = call(port, f"/notes/v2/connections?id={mnid}")
        check("movies not linked to passport", pnid not in {r.get("note_id") for r in mc.get("related") or []})
        priv = call(port, "/notes/v2/save", {"note_id": mnid, "private": True})
        check("private toggle", bool((priv.get("note") or {}).get("private")))
        check("private note connections off", call(port, f"/notes/v2/connections?id={mnid}").get("related_suppressed") == "private")

        bug = call(port, "/telemetry/bug-context")
        text = str(bug.get("formatted_text") or "")
        check("bug report Brain section", "Brain: backend=store" in text)
        check("bug report has no note content", all(tok not in text for tok in ("C01X00T47", "Passports", pnid)))
        h2 = call(port, "/health")
        check("perf.locks present", "locks" in (h2.get("perf") or {}))
        stop(proc)
        brain_dirs = list((data / "profiles").glob("*/brain"))
        check("store file on disk", bool(brain_dirs) and (brain_dirs[0] / "brain_graph.sqlite").exists())
        check("migration backup kept", bool(brain_dirs) and bool(list(brain_dirs[0].glob(".backup-0.48-*"))))
    finally:
        shutil.rmtree(data, ignore_errors=True)
    print(f"\n{'ALL PASSED' if not FAILS else 'FAILED: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
