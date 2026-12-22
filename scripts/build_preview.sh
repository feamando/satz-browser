#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

NO_UPDATER=0
STAGE_ARGS=("scripts/prepare_sidecar_bundle.py")
for arg in "$@"; do
  if [[ "$arg" == "--no-updater" ]]; then
    NO_UPDATER=1
  else
    STAGE_ARGS+=("$arg")
  fi
done

KEY_PATH="${HOME}/.tauri/satz.key"
if [[ "$NO_UPDATER" -eq 0 && -f "$KEY_PATH" && -z "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
  export TAURI_SIGNING_PRIVATE_KEY
  TAURI_SIGNING_PRIVATE_KEY="$(cat "$KEY_PATH")"
fi

if [[ "$NO_UPDATER" -eq 0 && -n "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
  if [[ -z "${TAURI_SIGNING_PRIVATE_KEY_PASSWORD:-}" && "${SATZ_ALLOW_UNPROTECTED_KEY:-}" != "1" ]]; then
    echo "[satz-build] Refusing to sign updater artifacts with empty TAURI_SIGNING_PRIVATE_KEY_PASSWORD. Set TAURI_SIGNING_PRIVATE_KEY_PASSWORD (or SATZ_ALLOW_UNPROTECTED_KEY=1 for explicit opt-out)." >&2
    exit 1
  fi
fi

echo "[satz-build] Staging sidecar & relocatable Python runtime..."
python3 "${STAGE_ARGS[@]}"

TAURI_ARGS=(--config src-tauri/tauri.bundle.conf.json)
if [[ "$NO_UPDATER" -eq 1 || -z "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
  if [[ "$NO_UPDATER" -eq 0 ]]; then
    echo "[satz-build] No ~/.tauri/satz.key or TAURI_SIGNING_PRIVATE_KEY found; disabling updater artifact signing (--no-updater)."
  fi
  TAURI_ARGS+=(--config src-tauri/tauri.bundle.noupdater.conf.json)
fi

echo "[satz-build] Running Tauri release bundle..."
export CI="${CI:-true}"
if [[ -x "${REPO_ROOT}/node_modules/.bin/tauri" ]]; then
  "${REPO_ROOT}/node_modules/.bin/tauri" build "${TAURI_ARGS[@]}"
else
  npm run tauri -- build "${TAURI_ARGS[@]}"
fi
echo "[satz-build] Done. .app / .dmg outputs are under src-tauri/target/release/bundle/"
echo "[satz-build] For downloaded unsigned .app previews on another Mac, run: xattr -cr /Applications/satz.app"
