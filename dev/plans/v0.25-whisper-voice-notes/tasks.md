# Tasks: `v0.25-whisper-voice-notes`

- **Plan:** [v1.md](v1.md)
- **Status:** Complete (Automated W1-W5 verified; live hardware Meet/YouTube audio smoke noted for interactive testing)
- **Target Version:** `v0.6.0`

## Milestone W1 · Brain Notes Storage, Search Index & Pinned `conv-notes` Shell
- [x] Extend `ENTITY_TYPE_DIRS` in `sidecar/satz_brain.py` with `"meeting_note": "Notes/Meetings"` and keep recent/pinned notes hot in `BRAIN.md` & `load_hot_entities`.
- [x] Create `sidecar/satz_notes.py` (`NotesManager`) with Markdown frontmatter CRUD, live incremental transcript flushing, `satz_notes_meta` + `satz_notes_fts` (FTS5) + Planck13 hybrid search, and startup reconciliation from `<profile>/brain/Notes/`.
- [x] Add `ensure_notes_conversation()` (`"notes"`, `"conv-notes"`, `"Notes"`) and pin/archive/delete guards + Rust unit tests in `src-tauri/src/db.rs` and `src-tauri/src/lib.rs`.
- [x] Add `"notes"` to `ConversationOrigin` (`src/types.ts`) and `systemPinned` in `src/rail.ts` with live recording indicator badge.

## Milestone W2 · Local Whisper Speech Engine & Model Management
- [x] Add `faster-whisper>=1.1.0` to `sidecar/requirements-runtime.txt` and add `HF_WHISPER_CATALOG` + `<app_data_dir>/models/whisper/` download/link management to `sidecar/satz_local_models.py` + `role_whisper` config.
- [x] Create `sidecar/satz_whisper.py` (`WhisperRuntime` with `faster-whisper` primary + `transformers` Whisper fallback, `TranscriptionSession` with energy VAD, 3-8s chunking, cross-channel echo suppression, dual-channel `You`/`Meeting` speaker attribution, crash-safe incremental Markdown flush, and post-recording LLM/extractive note summarization).
- [x] Expose `/audio/status`, `/audio/session/start`, `/audio/session/chunk`, `/audio/session/stream` (SSE), `/audio/session/pause`, `/audio/session/resume`, `/audio/session/stop`, and `/notes`, `/notes/detail`, `/notes/summarize`, `/notes/delete` in `sidecar/satz_models.py`.

## Milestone W3 · Native Cross-Platform Rust Audio Capture
- [x] Add `cpal = "=0.15.3"` and Windows audio features to `src-tauri/Cargo.toml`.
- [x] Create `src-tauri/src/audio_capture.rs` implementing:
  - Mic capture (`cpal` WASAPI shared-mode on Windows / CoreAudio on macOS).
  - Tab/system loopback capture (Windows WASAPI Process Loopback with default render loopback fallback; macOS CoreAudio Process Tap / ScreenCaptureKit audio-only with graceful mic-only fallback).
  - Zero-dep `44.1/48 kHz -> 16 kHz mono int16 PCM` resampler + 500ms chunk streamer to `/audio/session/chunk` + `satz://audio-level` RMS UI events.
- [x] Register `audio_check_capabilities`, `audio_start_capture`, `audio_pause_capture`, `audio_resume_capture`, and `audio_stop_capture` IPC commands in `src-tauri/src/lib.rs` (plus clean teardown on shutdown / `prepare_for_update`).

## Milestone W4 · Browser Chrome Controls, Voice Prompting & Pinned Notes UI
- [x] Add browser-chrome `[Rec]` button (`Record Meeting (Mic + Tab Audio)` / `Record Thought (Mic Only)`) with passive meeting-URL highlight and persistent live `● REC mm:ss · Pause · Stop · Open Note` pill in `src/tabs.ts` + `src/audio.ts` + `src/main.ts`.
- [x] Add `[Mic]` voice prompting button in Chat Composer (`src/chat.ts`), Command Bar (`src/start.ts`), and `Mod+Shift+Space` shortcut (`src/keys.ts`) with first-run Whisper Small 1-click download prompt.
- [x] Create `src/notes.ts` pinned Notes workspace (filter pills `All` / `Meetings` / `Thoughts` / `Notes` / `Pinned`, instant hybrid search, notes list, Markdown summary/action-items/notes editor, live speaker-attributed transcript pane, `[Summarize & Extract Actions]`, `[Draft follow-up email]`, and grounded Notes Chat rail).
- [x] Style strictly with `src/design-system/tokens.css` variables (zero raw hex, zero em/en dashes) and add all `notes.*` / `voice.*` keys to `src/i18n/catalog.ts`.

## Milestone W5 · Cross-Chat Note Tools, Settings, Verification & Closeout
- [x] Wire `search_notes`, `read_note`, and Read/Act-gated `save_note` in `sidecar/satz_web_harness.py` (ensuring zero AI/page path can start recording) and expose Whisper model setup in `sidecar/satz_tools/settings_models.py` + `src/knowledge.ts`.
- [x] Add `sidecar/test_whisper_notes.py` and prompt-injection red-team coverage in `sidecar/test_evals_and_redteam.py`.
- [x] Run full automated verification:
  - `cargo test --manifest-path src-tauri/Cargo.toml`
  - `python -m unittest sidecar.test_whisper_notes sidecar.test_satz_models sidecar.test_local_models sidecar.test_settings_tools sidecar.test_profile_transfer sidecar.test_evals_and_redteam`
  - `node scripts/i18n_extract.mjs --check && npm run build`
  - `python scripts/security_audit.py scan`
  - Windows `npx --no-install tauri build --no-bundle` binary build verification (interactive live Google Meet / YouTube click-through left for hardware session).
- [x] Write milestone notes in `dev/versions/NOTES_v0.25.md` and run `python scripts/dev_brain.py reindex && python scripts/dev_brain.py monitor && python scripts/dev_brain.py eval`.
